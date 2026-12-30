"""Точка входа FastAPI-приложения."""

import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, select

from .database import create_db_and_tables, engine
from . import models  # noqa: F401 — регистрация моделей в метаданных
from .routers import auth as auth_router
from .routers import autocomplete as autocomplete_router
from .routers import deals as deals_router
from .routers import documents as documents_router
from .routers import fields as fields_router
from .routers import roles as roles_router
from .routers import saby as saby_router
from .routers import saby_connection as saby_connection_router
from .routers import statuses as statuses_router
from .routers import test_run as test_run_router
from .routers import transport as transport_router
from .routers import users as users_router
from .routers import validation_settings as validation_settings_router
from .services import field_checklist
from .services import saby_import as saby_import_service
from .models import Deal, Role, Status, SyncError, TransportDocument, User, utcnow


def _migrate_document_tab_key() -> None:
    """Добавить колонку раздела документа, если её ещё нет."""
    with engine.begin() as connection:
        columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(document)")
        }
        if "tab_key" not in columns:
            connection.exec_driver_sql("ALTER TABLE document ADD COLUMN tab_key VARCHAR")


def _normalize_deal_statuses() -> None:
    """Вернуть в открытые сделки, отмеченные комплектными без полей."""
    with Session(engine) as session:
        open_status = session.exec(
            select(Status).where(Status.code == "open")
        ).first()
        deals = session.exec(
            select(Deal).where(Deal.status == "complete")
        ).all()
        for deal in deals:
            if field_checklist.get_checklist(session, deal.id).missing:
                deal.status = "open"
                if open_status is not None:
                    deal.status_id = open_status.id
                deal.updated_at = utcnow()
                session.add(deal)
        session.commit()


def _ensure_admin_users() -> None:
    """Выдать роль администратора почтам из ADMIN_EMAILS."""
    raw = os.getenv("ADMIN_EMAILS", "acidovsky@gmail.com,gss@tkdon.ru")
    emails = {email.strip().lower() for email in raw.split(",") if email.strip()}
    if not emails:
        return
    with Session(engine) as session:
        admin_role = session.exec(
            select(Role).where(Role.name == "admin")
        ).first()
        users = session.exec(select(User).where(User.email.in_(emails))).all()
        for user in users:
            if user.role != "admin":
                user.role = "admin"
            if admin_role is not None and user.role_id != admin_role.id:
                user.role_id = admin_role.id
            session.add(user)
        session.commit()


def _backfill_empty_document_payloads() -> None:
    """Дополнить payload документов снимком полей заказа.

    Ранее созданные вручную ЭЗЗ/путевой/ПЭ/ЭР/договор получали payload={}
    и в просмотре JSON были пустыми, а импортированные из Saby документы
    содержали только блок saby. Теперь при создании документ сразу получает
    снимок всех полей заказа, а существующим документам недостающие ключи
    снимка добавляются при старте (уже сохранённые значения не перетираем).
    """
    from .services import transport as transport_service

    with Session(engine) as session:
        documents = session.exec(select(TransportDocument)).all()
        changed = False
        for document in documents:
            if transport_service.refresh_document_payload_snapshot(
                session, document, overwrite=False
            ):
                changed = True
        if changed:
            session.commit()


def _clear_non_etrn_qr_urls() -> None:
    """Очистить ошибочно сохранённые QR-ссылки у не-ЭТрН документов.

    QR в Saby формируется только для ЭТрН; ранее ссылки на вложения могли
    ложно приниматься за QR.
    """
    with Session(engine) as session:
        documents = session.exec(
            select(TransportDocument).where(TransportDocument.saby_qr_url != "")
        ).all()
        changed = False
        for document in documents:
            if document.doc_type == "ETRN":
                continue
            document.saby_qr_url = ""
            session.add(document)
            changed = True
        if changed:
            session.commit()


def _resolve_draft_send_warnings() -> None:
    """Закрыть устаревшие предупреждения о черновике в Saby.

    Раньше создание ПЭ/ЭР/путевого/ЭЗЗ/договора черновиком в Saby
    записывалось как warning «saby_send» (и показывалось красным). Это
    нормальное состояние, а не замечание — закрываем такие предупреждения
    у не-ЭТрН документов; реальные ошибки (kind=error) не трогаем.
    """
    with Session(engine) as session:
        issues = session.exec(
            select(SyncError).where(
                SyncError.field_key == "saby_send",
                SyncError.resolved_at.is_(None),
                SyncError.doc_type != "ETRN",
            )
        ).all()
        changed = False
        for issue in issues:
            if issue.kind != "warning":
                continue
            issue.resolved_at = utcnow()
            session.add(issue)
            changed = True
        if changed:
            session.commit()


def _saby_poll_loop(stop_event: threading.Event) -> None:
    """Раз в интервал (по умолчанию 60 сек.) обновлять ожидающие документы из Saby.

    Подхватывает подписания контрагентов без нажатия кнопки: ход документа,
    принятый статус и автостатус при подтверждении перевозчиком.
    Интервал задаётся SABY_POLL_INTERVAL_SECONDS (0 — опрос выключен).
    """
    try:
        base_interval = int(os.environ.get("SABY_POLL_INTERVAL_SECONDS", "60"))
    except ValueError:
        base_interval = 60
    if base_interval <= 0:
        return
    interval = base_interval
    while not stop_event.wait(interval):
        pending = 0
        try:
            with Session(engine) as session:
                pending = saby_import_service.refresh_pending_documents(session)
        except Exception:
            pending = 0
        # Нет документов в ожидании подписания — проверяем реже (×5),
        # появились — снова каждую минуту.
        interval = base_interval if pending > 0 else base_interval * 5


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Создать таблицы при старте и корректно закрыть ресурсы."""
    create_db_and_tables()
    _migrate_document_tab_key()
    _normalize_deal_statuses()
    _backfill_empty_document_payloads()
    _clear_non_etrn_qr_urls()
    _resolve_draft_send_warnings()
    _ensure_admin_users()
    stop_event = threading.Event()
    poll_thread = threading.Thread(
        target=_saby_poll_loop, args=(stop_event,), daemon=True, name="saby-poll"
    )
    poll_thread.start()
    yield
    stop_event.set()


app = FastAPI(
    title="Logist Docs Agent API",
    version="2.0.0",
    lifespan=lifespan,
)

# Frontend будет жить на localhost:5173.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(auth_router.router)
app.include_router(deals_router.router)
app.include_router(documents_router.router)
app.include_router(fields_router.router)
app.include_router(roles_router.router)
app.include_router(statuses_router.router)
app.include_router(saby_router.router)
app.include_router(saby_connection_router.router)
app.include_router(test_run_router.router)
app.include_router(transport_router.router)
app.include_router(users_router.router)
app.include_router(validation_settings_router.router)
app.include_router(autocomplete_router.router)


@app.get("/api/health")
def health() -> dict[str, str]:
    """Проверка, что backend жив."""
    return {"status": "ok"}


# Раздача собранного frontend из одной точки с backend.
# Это упрощает локальный запуск и публикацию через один порт/туннель.
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

if FRONTEND_DIST.is_dir():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    def serve_frontend(full_path: str) -> FileResponse:
        """Отдать файл из сборки frontend или index.html для SPA-маршрутов."""
        if full_path.startswith("api/"):
            # Неизвестные API-маршруты не должны отдавать HTML.
            from fastapi import HTTPException, status

            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

        file_path = (FRONTEND_DIST / full_path).resolve()
        if full_path and FRONTEND_DIST.resolve() in file_path.parents and file_path.is_file():
            return FileResponse(file_path)

        return FileResponse(FRONTEND_DIST / "index.html")
