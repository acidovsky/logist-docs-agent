"""Роутер документов сделки: загрузка, список, чек-лист и удаление."""

import csv
import io
import logging
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlmodel import Session, col, select

from ..auth import get_current_user
from ..database import get_session
from ..models import Deal, Document, User, utcnow
from ..schemas import ChecklistRead, DocumentRead, DocumentTextRead
from ..services import classifier, ocr

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["documents"])

# Папка для файлов относительно рабочей директории backend.
UPLOAD_DIR = Path("uploads")

# Обязательные документы и допустимые типы (пока хардкод на бэкенде).
REQUIRED_DOCUMENTS = ["ТТН", "CMR", "Счёт", "Акт"]
DOCUMENT_TYPES = ["ТТН", "CMR", "Счёт", "Акт", "Другое"]
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}


def _get_owned_document(
    document_id: int,
    current_user: User,
    session: Session,
) -> Document:
    """Найти документ и проверить права на его сделку."""
    document = session.exec(
        select(Document).where(Document.id == document_id)
    ).first()
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )
    _get_owned_deal(document.deal_id, current_user, session)
    return document


def _get_owned_deal(deal_id: int, current_user: User, session: Session) -> Deal:
    """Найти сделку, принадлежащую текущему пользователю."""
    deal = session.exec(
        select(Deal).where(
            Deal.id == deal_id,
            Deal.owner_id == current_user.id,
        )
    ).first()
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет прав доступа к сделке",
        )
    return deal


@router.post(
    "/deals/{deal_id}/documents",
    response_model=list[DocumentRead],
    status_code=status.HTTP_201_CREATED,
)
def upload_documents(
    deal_id: int,
    files: list[UploadFile] = File(...),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[Document]:
    """Загрузить файлы: сохранить, распознать и классифицировать."""
    deal = _get_owned_deal(deal_id, current_user, session)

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

        result = classifier.classify_document(ocr_text, DOCUMENT_TYPES)
        document = Document(
            deal_id=deal.id,
            doc_type=result["type"],
            filename=original_name,
            file_path=str(file_path),
            ocr_text=ocr_text or None,
            confidence=result["confidence"],
        )
        session.add(document)
        created.append(document)

    session.commit()
    for document in created:
        session.refresh(document)
    return created


@router.get("/deals/{deal_id}/documents", response_model=list[DocumentRead])
def list_documents(
    deal_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[Document]:
    """Список документов сделки."""
    deal = _get_owned_deal(deal_id, current_user, session)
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
    """Проверить комплектность пакета документов сделки."""
    deal = _get_owned_deal(deal_id, current_user, session)
    documents = session.exec(
        select(Document.doc_type).where(Document.deal_id == deal.id)
    ).all()
    found = {doc_type for doc_type in documents if doc_type}
    return ChecklistRead(
        present=[name for name in REQUIRED_DOCUMENTS if name in found],
        missing=[name for name in REQUIRED_DOCUMENTS if name not in found],
    )


@router.get("/documents/{document_id}/file")
def get_document_file(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> FileResponse:
    """Отдать исходный файл документа на просмотр."""
    document = _get_owned_document(document_id, current_user, session)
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
    document = _get_owned_document(document_id, current_user, session)
    if not document.ocr_text:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="OCR text not found",
        )
    return DocumentTextRead(
        document_id=document_id,
        ocr_text=document.ocr_text,
    )


@router.get("/document-states", response_model=dict[int, list[str]])
def list_document_states(
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[int, list[str]]:
    """Вернуть наличные типы документов по всем сделкам пользователя."""
    deal_ids = session.exec(
        select(Deal.id).where(Deal.owner_id == current_user.id)
    ).all()
    states: dict[int, list[str]] = {}
    if not deal_ids:
        return states

    rows = session.exec(
        select(Document.deal_id, Document.doc_type).where(
            col(Document.deal_id).in_(deal_ids)
        )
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
    _get_owned_deal(deal_id, current_user, session)
    documents = session.exec(
        select(Document).where(Document.deal_id == deal_id)
    ).all()

    output = io.StringIO()
    # Разделитель точка с запятой и BOM нужны для корректного открытия в Excel.
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Имя файла", "Тип", "Статус", "Уверенность", "Дата загрузки"])

    for doc in documents:
        writer.writerow(
            [
                doc.filename,
                doc.doc_type or "Не определен",
                "загружен",
                "" if doc.confidence is None else f"{doc.confidence:.2f}",
                doc.uploaded_at.isoformat(),
            ]
        )

    found_types = {doc.doc_type for doc in documents}
    for name in REQUIRED_DOCUMENTS:
        if name not in found_types:
            writer.writerow(["", name, "отсутствует", "", ""])

    content = "\ufeff" + output.getvalue()
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="checklist_{deal_id}.csv"'},
    )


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
