"""Роутер документов сделки: загрузка, список, чек-лист и удаление."""

import csv
import io
import logging
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlmodel import Session, select

from ..auth import get_current_user
from ..database import get_session
from ..document_types import DOCUMENT_TYPES
from ..field_schema import OTHER_TAB_KEY, TAB_BY_KEY
from ..models import Deal, Document, User, utcnow
from ..schemas import (
    ChecklistRead,
    DocumentRead,
    DocumentTabUpdate,
    DocumentTextRead,
    DocumentTypeUpdate,
)
from ..services import classifier, deal_fields, field_checklist, ocr

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["documents"])

# Папка для файлов относительно рабочей директории backend.
UPLOAD_DIR = Path("uploads")

ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".pdf",
    ".bmp", ".tif", ".tiff", ".webp",
    ".doc", ".docx",
}


def _find_deal(deal_id: int, session: Session) -> Deal:
    """Найти сделку по идентификатору."""
    deal = session.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Deal not found",
        )
    return deal


def _get_deal_for_read(deal_id: int, current_user: User, session: Session) -> Deal:
    """Просмотр сделки доступен любому авторизованному пользователю."""
    return _find_deal(deal_id, session)


def _get_owned_deal(deal_id: int, current_user: User, session: Session) -> Deal:
    """Изменить сделку может её владелец или администратор."""
    deal = _find_deal(deal_id, session)
    if deal.owner_id != current_user.id and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет прав доступа к сделке",
        )
    return deal


def _resolve_upload_tab(tab: str) -> str | None:
    """Проверить раздел загрузки. «Другое» означает документ без раздела."""
    if tab == OTHER_TAB_KEY:
        return None
    if tab not in TAB_BY_KEY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Неизвестный раздел полей сделки",
        )
    return tab


def _find_document(document_id: int, session: Session) -> Document:
    """Найти документ по идентификатору."""
    document = session.get(Document, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )
    return document


def _get_read_document(
    document_id: int,
    current_user: User,
    session: Session,
) -> Document:
    """Документ доступен для просмотра всем пользователям."""
    document = _find_document(document_id, session)
    _get_deal_for_read(document.deal_id, current_user, session)
    return document


def _get_owned_document(
    document_id: int,
    current_user: User,
    session: Session,
) -> Document:
    """Изменить документ может владелец сделки или администратор."""
    document = _find_document(document_id, session)
    _get_owned_deal(document.deal_id, current_user, session)
    return document


@router.post(
    "/deals/{deal_id}/documents",
    response_model=list[DocumentRead],
    status_code=status.HTTP_201_CREATED,
)
def upload_documents(
    deal_id: int,
    tab: str = Query(..., description="Ключ раздела полей или 'other'"),
    files: list[UploadFile] = File(...),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[Document]:
    """Загрузить файлы в выбранный раздел: сохранить, распознать, извлечь поля."""
    deal = _get_owned_deal(deal_id, current_user, session)
    tab_key = _resolve_upload_tab(tab)

    deal_dir = UPLOAD_DIR / str(deal_id)
    deal_dir.mkdir(parents=True, exist_ok=True)

    created: list[Document] = []
    for file in files:
        original_name = file.filename or "unnamed"
        suffix = Path(original_name).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported file type: {suffix}",
            )

        # Префикс по времени защищает от перезаписи одноимённых файлов.
        unique_name = f"{utcnow().strftime('%Y%m%d%H%M%S%f')}_{original_name}"
        file_path = deal_dir / unique_name
        with file_path.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        ocr_text = ""
        try:
            ocr_text = ocr.extract_text(file_path)
        except Exception:
            logger.exception("Не удалось распознать файл %s", unique_name)

        result = classifier.classify_document(
            ocr_text,
            DOCUMENT_TYPES,
            filename=original_name,
            tab_key=tab_key,
        )
        document = Document(
            deal_id=deal.id,
            doc_type=result["type"],
            filename=original_name,
            file_path=str(file_path),
            tab_key=tab_key,
            ocr_text=ocr_text or None,
            confidence=result["confidence"],
            doc_type_source=result.get("source", "ocr"),
            doc_type_manual=False,
        )
        session.add(document)
        created.append(document)

    session.commit()
    for document in created:
        session.refresh(document)

    # Документ дополняет только тот раздел, в который он загружен.
    # Документы из «Другое» поля не изменяют.
    if tab_key:
        for document in created:
            try:
                deal_fields.merge_document(session, deal.id, document, tab_key)
            except Exception:
                logger.exception("Не удалось извлечь поля из документа %s", document.id)

    return created


@router.get("/deals/{deal_id}/documents", response_model=list[DocumentRead])
def list_documents(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[Document]:
    """Список документов сделки."""
    deal = _get_deal_for_read(deal_id, current_user, session)
    documents = session.exec(
        select(Document)
        .where(Document.deal_id == deal.id)
        .order_by(Document.uploaded_at)
    ).all()
    return list(documents)


@router.get("/deals/{deal_id}/checklist", response_model=ChecklistRead)
def get_checklist(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ChecklistRead:
    """Проверить комплектность сделки по заполненным полям."""
    _get_deal_for_read(deal_id, current_user, session)
    return field_checklist.get_checklist(session, deal_id)


@router.get("/documents/{document_id}/file")
def get_document_file(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> FileResponse:
    """Отдать исходный файл документа на просмотр."""
    document = _get_read_document(document_id, current_user, session)
    file_path = Path(document.file_path).resolve()
    upload_root = UPLOAD_DIR.resolve()

    # Не разрешаем выход за пределы каталога загрузок.
    if upload_root not in file_path.parents or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found",
        )

    return FileResponse(path=file_path, filename=document.filename)


@router.get("/documents/{document_id}/text", response_model=DocumentTextRead)
def get_document_text(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DocumentTextRead:
    """Отдать распознанный текст документа."""
    document = _get_read_document(document_id, current_user, session)
    if not document.ocr_text:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="OCR text not found",
        )
    return DocumentTextRead(
        document_id=document_id,
        ocr_text=document.ocr_text,
    )


@router.get("/document-types", response_model=list[str])
def list_document_types() -> list[str]:
    """Список типов, доступных для ручной корректировки в интерфейсе."""
    return DOCUMENT_TYPES


@router.get("/document-states", response_model=dict[int, list[str]])
def list_document_states(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[int, list[str]]:
    """Вернуть наличные типы документов по всем сделкам."""
    states: dict[int, list[str]] = {}
    rows = session.exec(
        select(Document.deal_id, Document.doc_type)
    ).all()
    for deal_id, doc_type in rows:
        if not doc_type:
            continue
        types = states.setdefault(deal_id, [])
        if doc_type not in types:
            types.append(doc_type)
    return states


@router.get("/deals/{deal_id}/checklist/export")
def export_checklist(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Response:
    """Сформировать чек-лист сделки в CSV для выгрузки."""
    _get_deal_for_read(deal_id, current_user, session)

    output = io.StringIO()
    # Разделитель точка с запятой и BOM нужны для корректного открытия в Excel.
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Раздел", "Статус", "Не хватает полей"])

    for detail in field_checklist.checklist_details(session, deal_id):
        writer.writerow(
            [detail["label"], detail["status"], detail["missing_fields"]]
        )

    content = "\ufeff" + output.getvalue()
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="checklist_{deal_id}.csv"'},
    )


@router.patch("/documents/{document_id}/type", response_model=DocumentRead)
def update_document_type(
    document_id: int,
    payload: DocumentTypeUpdate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Document:
    """Вручную установить тип документа; автоматика его не перезапишет."""
    document = _get_owned_document(document_id, current_user, session)
    if payload.doc_type not in DOCUMENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Неизвестный тип документа",
        )
    document.doc_type = payload.doc_type
    document.doc_type_source = "manual"
    document.doc_type_manual = True
    document.confidence = 1.0
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


@router.patch("/documents/{document_id}/tab", response_model=DocumentRead)
def update_document_tab(
    document_id: int,
    payload: DocumentTabUpdate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Document:
    """Перенести документ в другой раздел и переизвлечь из него поля.

    Значение 'other' означает «без раздела» (вкладка «Другое»). Перенос в
    раздел запускает извлечение полей и дополняет раздел; ручные значения
    полей при этом не перезаписываются.
    """
    document = _get_owned_document(document_id, current_user, session)
    tab_key = _resolve_upload_tab(payload.tab)

    document.tab_key = tab_key
    session.add(document)
    session.commit()
    session.refresh(document)

    if tab_key:
        try:
            deal_fields.merge_document(session, document.deal_id, document, tab_key)
        except Exception:
            logger.exception(
                "Не удалось извлечь поля из документа %s при переносе", document.id
            )

    return document


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Удалить документ и его файл с диска."""
    document = _get_owned_document(document_id, current_user, session)

    file_path = Path(document.file_path)
    if file_path.exists():
        file_path.unlink()

    session.delete(document)
    session.commit()
    return {"ok": True}
