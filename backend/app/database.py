"""Подключение к базе данных SQLModel."""

import os

from dotenv import load_dotenv
from sqlalchemy import inspect
from sqlmodel import Session, SQLModel, create_engine

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data.db")

# SQLite в FastAPI требует отключения проверки потока для синхронных сессий.
if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False},
        echo=False,
    )
else:
    engine = create_engine(DATABASE_URL, echo=False)


def _ensure_document_columns() -> None:
    """Добавить новые поля документа в уже существующую БД.

    create_all не меняет структуру готовых таблиц, поэтому колонки,
    появившиеся после первого запуска, добавляем явно.
    """
    if "document" not in inspect(engine).get_table_names():
        return
    existing = {column["name"] for column in inspect(engine).get_columns("document")}
    statements: list[str] = []
    if "doc_type_source" not in existing:
        statements.append(
            "ALTER TABLE document ADD COLUMN doc_type_source VARCHAR DEFAULT 'ocr'"
        )
    if "doc_type_manual" not in existing:
        statements.append(
            "ALTER TABLE document ADD COLUMN doc_type_manual BOOLEAN DEFAULT 0"
        )
    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.exec_driver_sql(statement)


def _ensure_user_columns() -> None:
    """Добавить новые колонки пользователя в уже существующую БД."""
    if "user" not in inspect(engine).get_table_names():
        return
    existing = {column["name"] for column in inspect(engine).get_columns("user")}
    additions = {
        "role": "VARCHAR DEFAULT 'user'",
        "last_name": "VARCHAR DEFAULT ''",
        "first_name": "VARCHAR DEFAULT ''",
        "middle_name": "VARCHAR DEFAULT ''",
        "position": "VARCHAR DEFAULT ''",
        "phone": "VARCHAR DEFAULT ''",
    }
    statements = [
        f"ALTER TABLE user ADD COLUMN {name} {decl}"
        for name, decl in additions.items()
        if name not in existing
    ]
    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.exec_driver_sql(statement)


def _ensure_role_status_columns() -> None:
    """Добавить ссылки на роль и статус в уже существующие таблицы.

    create_all не меняет готовые таблицы, поэтому новые колонки добавляем
    вручную. SQLite не требует отдельной миграции внешних ключей.
    """
    tables = set(inspect(engine).get_table_names())
    statements: list[str] = []

    if "user" in tables:
        existing = {column["name"] for column in inspect(engine).get_columns("user")}
        if "role_id" not in existing:
            statements.append("ALTER TABLE user ADD COLUMN role_id INTEGER")

    if "deal" in tables:
        existing = {column["name"] for column in inspect(engine).get_columns("deal")}
        if "status_id" not in existing:
            statements.append("ALTER TABLE deal ADD COLUMN status_id INTEGER")
        if "assigned_to_id" not in existing:
            statements.append("ALTER TABLE deal ADD COLUMN assigned_to_id INTEGER")

    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.exec_driver_sql(statement)


def _ensure_deal_scenario_columns() -> None:
    """Добавить поля сценария перевозки в уже существующую таблицу deal."""
    if "deal" not in inspect(engine).get_table_names():
        return
    existing = {column["name"] for column in inspect(engine).get_columns("deal")}
    statements: list[str] = []
    if "carrier_type" not in existing:
        statements.append(
            "ALTER TABLE deal ADD COLUMN carrier_type VARCHAR DEFAULT 'own'"
        )
    if "has_expeditor" not in existing:
        statements.append(
            "ALTER TABLE deal ADD COLUMN has_expeditor BOOLEAN DEFAULT 0"
        )
    if "takes_ownership" not in existing:
        statements.append(
            "ALTER TABLE deal ADD COLUMN takes_ownership BOOLEAN DEFAULT 0"
        )
    if "expeditor_side" not in existing:
        statements.append(
            "ALTER TABLE deal ADD COLUMN expeditor_side VARCHAR DEFAULT ''"
        )
    if "deleted_at" not in existing:
        statements.append("ALTER TABLE deal ADD COLUMN deleted_at DATETIME")
    if "source" not in existing:
        statements.append("ALTER TABLE deal ADD COLUMN source VARCHAR DEFAULT ''")
    if "saby_doc_id" not in existing:
        statements.append("ALTER TABLE deal ADD COLUMN saby_doc_id VARCHAR")
    number_missing = "number" not in existing
    if number_missing:
        statements.append("ALTER TABLE deal ADD COLUMN number INTEGER")
    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.exec_driver_sql(statement)
    if number_missing:
        # Существующим заказам номер = их id (уникально и по порядку).
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE deal SET number = id WHERE number IS NULL"
            )


def _ensure_transport_document_columns() -> None:
    """Добавить поля QR из Saby и снимка полей в существующую таблицу."""
    if "transportdocument" not in inspect(engine).get_table_names():
        return
    existing = {
        column["name"] for column in inspect(engine).get_columns("transportdocument")
    }
    statements: list[str] = []
    if "saby_qr_url" not in existing:
        statements.append(
            "ALTER TABLE transportdocument ADD COLUMN saby_qr_url VARCHAR DEFAULT ''"
        )
    if "payload" not in existing:
        statements.append(
            "ALTER TABLE transportdocument ADD COLUMN payload JSON DEFAULT '{}'"
        )
    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.exec_driver_sql(statement)


def _ensure_sync_error_columns() -> None:
    """Добавить kind (error|warning) в существующую таблицу syncerror."""
    if "syncerror" not in inspect(engine).get_table_names():
        return
    existing = {
        column["name"] for column in inspect(engine).get_columns("syncerror")
    }
    if "kind" not in existing:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE syncerror ADD COLUMN kind VARCHAR DEFAULT 'error'"
            )


def _seed_roles_statuses() -> None:
    """Заполнить стартовые роли, статусы и ссылки у старых записей."""
    # Локальный импорт разрывает цикл database → services → models → database.
    from .services.deal_access import seed_roles_statuses

    with Session(engine) as session:
        seed_roles_statuses(session)


def create_db_and_tables() -> None:
    """Создать таблицы при первом запуске и обновить структуру."""
    SQLModel.metadata.create_all(engine)
    _ensure_document_columns()
    _ensure_user_columns()
    _ensure_role_status_columns()
    _ensure_deal_scenario_columns()
    _ensure_transport_document_columns()
    _ensure_sync_error_columns()
    _seed_roles_statuses()


def get_session():
    """Отдать сессию БД для Depends."""
    with Session(engine) as session:
        yield session
