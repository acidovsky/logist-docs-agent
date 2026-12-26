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
from ..models import Deal, Document, DocumentComment, User, utcnow
from ..schemas import (
    ChecklistRead,
    DocumentCommentCreate,
    DocumentCommentRead,
    DocumentRead,
    DocumentTabUpdate,
    DocumentTextRead,
    DocumentTypeUpdate,
)
from ..services import (
    activity,
    classifier,
    deal_access,
    deal_fields,
    field_checklist,
    ocr,
    transport,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["documents"])

# Папка для файлов относительно рабочей директории backend.
UPLOAD_DIR = Path("uploads")

ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".pdf",
    ".bmp", ".tif", ".tiff", ".webp",
    ".doc", ".docx",
}


def _get_deal_for_read(deal_id: int, current_user: User, session: Session) -> Deal:
    """Просмотр сделки разрешает сервис доступа (матрица и участие)."""
    return deal_access.require_view(deal_id, current_user, session)


def _get_owned_deal(deal_id: int, current_user: User, session: Session) -> Deal:
    """Изменение сделки разрешает сервис доступа (владелец, назначенный, admin)."""
    return deal_access.require_edit(deal_id, current_user, session)


# Зона загрузки: файл можно кидать в общую кучу карточки сделки — система
# сама определит тип и разложит по разделу (зеркало DOCUMENT_TYPE_TABS фронта).
AUTO_TAB_BY_DOC_TYPE: dict[str, str] = {
    "СТС": "vehicles",
    "ВУ": "drivers",
    "Паспорт": "drivers",
    "ДОПОГ": "drivers",
    "Анкета": "drivers",
    "ТТН": "transportations",
    "CMR": "transportations",
    "Счёт": "cost",
    "УПД": "cost",
    "Корректировка": "cost",
    "Акт сверки": "cost",
    "Акт": "cost",
    "Реквизиты": "counterparties",
    "Выписка ЕГРН": "counterparties",
    "Уведомление": "counterparties",
    "Коммерческое предложение": "counterparties",
}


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
    tab: str | None = Query(
        default=None,
        description="Ключ раздела полей, 'other' или пусто для автораспределения",
    ),
    files: list[UploadFile] = File(...),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[Document]:
    """Загрузить файлы: в выбранный раздел или с автораспределением по типу."""
    deal = _get_owned_deal(deal_id, current_user, session)
    explicit_tab = _resolve_upload_tab(tab) if tab else None
    auto_distribute = tab is None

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

        # Типы уже имеющихся документов раздела — контекст для пустых
        # сторон документов (например, оборот ВУ с одним номером).
        own_tab_types: list[str] = []
        if explicit_tab:
            own_tab_types = [
                d.doc_type
                for d in session.exec(
                    select(Document).where(
                        Document.deal_id == deal.id,
                        Document.tab_key == explicit_tab,
                    )
                ).all()
                if d.doc_type
            ]
        own_tab_types += [
            d.doc_type for d in created if d.tab_key == explicit_tab and d.doc_type
        ]

        result = classifier.classify_document(
            ocr_text,
            DOCUMENT_TYPES,
            filename=original_name,
            tab_key=explicit_tab,
            own_tab_types=own_tab_types or None,
        )
        # Без явной вкладки раздел определяет тип документа.
        document_tab = (
            AUTO_TAB_BY_DOC_TYPE.get(result["type"]) if auto_distribute else explicit_tab
        )
        document = Document(
            deal_id=deal.id,
            doc_type=result["type"],
            filename=original_name,
            file_path=str(file_path),
            tab_key=document_tab,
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

    # Документ дополняет только свой раздел; из «Другого» поля не меняются.
    for document in created:
        if document.tab_key:
            try:
                deal_fields.merge_document(
                    session, deal.id, document, document.tab_key
                )
            except Exception:
                logger.exception("Не удалось извлечь поля из документа %s", document.id)

    # Журнал действий: загрузка каждого файла — в историю заказа.
    for document in created:
        section = (
            TAB_BY_KEY.get(document.tab_key, {}).get("label", document.tab_key)
            if document.tab_key
            else "Без раздела"
        )
        activity.log_activity(
            session, deal.id, current_user,
            title=f"Загружен документ «{document.filename}»",
            description=f"Раздел: {section} · тип: {document.doc_type or '—'}",
            payload={"document_id": document.id, "tab": document.tab_key or ""},
        )
    if created:
        session.commit()
        # Документы могли заполнить поля — пересчитываем проверки ЭТрН
        # и помечаем черновики Saby к фоновому обновлению.
        transport.on_deal_changed(session, deal.id)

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


@router.get(
    "/deals/{deal_id}/documents/{document_id}/comments",
    response_model=list[DocumentCommentRead],
)
def list_document_comments(
    deal_id: int,
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[DocumentComment]:
    """Комментарии сотрудников к документу сделки."""
    _get_deal_for_read(deal_id, current_user, session)
    document = _find_document(document_id, session)
    if document.deal_id != deal_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Документ не найден"
        )
    return list(
        session.exec(
            select(DocumentComment)
            .where(DocumentComment.document_id == document_id)
            .order_by(DocumentComment.created_at, DocumentComment.id)
        ).all()
    )


@router.post(
    "/deals/{deal_id}/documents/{document_id}/comments",
    response_model=DocumentCommentRead,
    status_code=status.HTTP_201_CREATED,
)
def create_document_comment(
    deal_id: int,
    document_id: int,
    payload: DocumentCommentCreate,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DocumentComment:
    """Добавить комментарий к документу сделки."""
    deal = _get_owned_deal(deal_id, current_user, session)
    document = _find_document(document_id, session)
    if document.deal_id != deal_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Документ не найден"
        )
    text = (payload.text or "").strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Текст комментария пустой"
        )
    comment = DocumentComment(
        deal_id=deal.id,
        document_id=document.id,
        author_id=current_user.id,
        author_email=current_user.email,
        text=text,
    )
    session.add(comment)
    activity.log_activity(
        session, deal.id, current_user,
        title=f"Комментарий к документу «{document.filename}»",
        description=text,
        payload={"document_id": document.id},
    )
    session.commit()
    session.refresh(comment)
    return comment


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
    """Вернуть наличные типы документов по доступным сделкам."""
    states: dict[int, list[str]] = {}
    visible_ids = {
        deal.id
        for deal in session.exec(select(Deal)).all()
        if deal_access.get_permissions(current_user, deal, session).can_view
    }
    if not visible_ids:
        return states
    rows = session.exec(
        select(Document.deal_id, Document.doc_type).where(
            Document.deal_id.in_(visible_ids)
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
    old_type = document.doc_type or "—"
    document.doc_type = payload.doc_type
    document.doc_type_source = "manual"
    document.doc_type_manual = True
    document.confidence = 1.0
    session.add(document)
    if old_type != payload.doc_type:
        activity.log_activity(
            session, document.deal_id, current_user,
            title=f"Изменён тип документа «{document.filename}»",
            description=f"{old_type} → {payload.doc_type}",
            payload={"document_id": document.id},
        )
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

    def _section_label(key: str | None) -> str:
        if not key:
            return "Без раздела"
        tab = TAB_BY_KEY.get(key)
        return str(tab.get("label") or key) if tab else key

    old_label = _section_label(document.tab_key)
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
        transport.on_deal_changed(session, document.deal_id)

    new_label = _section_label(tab_key)
    if old_label != new_label:
        activity.log_activity(
            session, document.deal_id, current_user,
            title=f"Документ «{document.filename}» перенесён в раздел",
            description=f"{old_label} → {new_label}",
            payload={"document_id": document.id, "tab": tab_key or ""},
        )
        session.commit()

    return document


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, bool]:
    """Удалить документ и его файл с диска."""
    document = _get_owned_document(document_id, current_user, session)
    deal_id = document.deal_id
    filename = document.filename

    file_path = Path(document.file_path)
    if file_path.exists():
        file_path.unlink()

    session.delete(document)
    activity.log_activity(
        session, deal_id, current_user,
        title=f"Удалён документ «{filename}»",
        payload={"document_id": document_id},
    )
    session.commit()
    return {"ok": True}
