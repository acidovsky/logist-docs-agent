"""Роутер импорта контрагентов из Saby в сделки."""

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlmodel import Session
from urllib.parse import quote

from ..auth import get_current_user
from ..database import get_session
from ..models import Deal, User
from ..schemas import (
    DealFieldsRead,
    SabyCounterpartyRead,
    SabyDocumentDetailRead,
    SabyDocumentItemRead,
    SabyImportRequest,
    SabyTypeRead,
)
from ..services import activity, deal_access, deal_fields, saby_import, transport

router = APIRouter(tags=["saby"])
SabyError = saby_import.SabyError


def _get_owned_deal(
    deal_id: int,
    current_user: User,
    session: Session,
) -> Deal:
    """Импорт в сделку разрешён тем, кто может её редактировать."""
    return deal_access.require_edit(deal_id, current_user, session)


def _check_credentials() -> None:
    if not saby_import.has_real_credentials():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нет ключей Saby: заполните .saby.local.json",
        )


@router.get("/api/saby/counterparties", response_model=list[SabyCounterpartyRead])
def get_counterparties(
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    """Контрагенты из входящих документов Saby за период."""
    _check_credentials()
    try:
        return saby_import.list_counterparties(date_from, date_to, refresh, session=session)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except SabyError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.post("/api/deals/{deal_id}/saby/counterparties", response_model=DealFieldsRead)
def import_counterparties(
    deal_id: int,
    payload: SabyImportRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DealFieldsRead:
    """Добавить выбранных контрагентов в сделку."""
    _get_owned_deal(deal_id, current_user, session)
    _check_credentials()
    try:
        changed = saby_import.import_to_deal(
            session,
            deal_id,
            payload.inns,
            payload.date_from,
            payload.date_to,
            payload.refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except SabyError as exc:
        activity.log_activity(
            session, deal_id, current_user,
            title="Ошибка импорта контрагентов из Saby",
            description=str(exc),
            event_type="error",
        )
        session.commit()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    activity.log_activity(
        session, deal_id, current_user,
        title="Импортированы контрагенты из Saby",
        description=f"Запрошено ИНН: {len(payload.inns)} · добавлено/обновлено записей: {changed}",
        payload={"inns": payload.inns, "changed": changed},
    )
    session.commit()
    transport.on_deal_changed(session, deal_id)

    record = deal_fields.get_or_create(session, deal_id)
    return deal_fields.build_response(deal_id, record.rows)


@router.get("/api/saby/types", response_model=list[SabyTypeRead])
def get_document_types(
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    """Типы документов Saby, доступные приложению, с количеством документов."""
    _check_credentials()
    try:
        return saby_import.list_document_types(date_from, date_to, refresh, session=session)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except SabyError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/api/saby/documents", response_model=list[SabyDocumentItemRead])
def get_documents(
    type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    refresh: bool = False,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    """Документы Saby за период: все типы или один выбранный."""
    _check_credentials()
    try:
        return saby_import.list_documents(date_from, date_to, type, refresh, session=session)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except SabyError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/api/saby/documents/detail", response_model=SabyDocumentDetailRead)
def get_document_detail(
    document_id: str,
    refresh: bool = False,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Карточка документа Saby с реквизитами и ссылками на файлы."""
    _check_credentials()
    try:
        return saby_import.get_document_detail(document_id, refresh, session=session)
    except SabyError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get("/api/saby/documents/file")
def get_document_file(
    document_id: str,
    kind: str = "pdf",
    current_user: User = Depends(get_current_user),
) -> Response:
    """Скачать PDF или XML-архив документа Saby (проксирует с токеном)."""
    _check_credentials()
    if kind not in ("pdf", "archive"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="kind: pdf или archive")
    try:
        data, filename, media_type = saby_import.download_document_file(document_id, kind)
    except SabyError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    # Имя файла может содержать кириллицу — передаём его по RFC 5987.
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": disposition},
    )
