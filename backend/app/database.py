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
    """Добавить колонку роли пользователя в уже существующую БД."""
    if "user" not in inspect(engine).get_table_names():
        return
    existing = {column["name"] for column in inspect(engine).get_columns("user")}
    if "role" not in existing:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE user ADD COLUMN role VARCHAR DEFAULT 'user'"
            )


def create_db_and_tables() -> None:
    """Создать таблицы при первом запуске и обновить структуру документа."""
    SQLModel.metadata.create_all(engine)
    _ensure_document_columns()
    _ensure_user_columns()


def get_session():
    """Отдать сессию БД для Depends."""
    with Session(engine) as session:
        yield session
