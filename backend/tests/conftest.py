"""Общие фикстуры backend-тестов (pytest).

Тесты гоняются на временной in-memory SQLite: таблицы пересоздаются
перед каждым тестом, роли/статусы/матрица доступа сеются штатным
seed_roles_statuses. Рабочая база (data.db) тестами не трогается.

Запуск из папки backend:  .venv\\Scripts\\python.exe -m pytest tests -q
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select
from sqlmodel.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.auth import create_access_token  # noqa: E402
from app.database import get_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Role, User  # noqa: E402
from app.services.deal_access import seed_roles_statuses  # noqa: E402

ADMIN_EMAIL = "admin@test.local"
USER_EMAIL = "user@test.local"

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


def auth_headers(email: str) -> dict[str, str]:
    """Заголовки авторизации для прямого вызова API без логина."""
    token = create_access_token({"sub": email})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    """Чистая БД с посеянными ролями/статусами и двумя пользователями."""
    # В тестах фоновое автообновление черновиков Saby выключаем: потоки
    # ходили бы в реальную БД/Saby. Саму синхронизацию проверяем напрямую.
    monkeypatch.setenv("SABY_DRAFT_AUTOSYNC", "0")
    # Vision-разбор ходит во внешний DeepSeek — в тестах выключаем.
    monkeypatch.setenv("DEEPSEEK_VISION", "0")
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        seed_roles_statuses(session)
        admin_role = session.exec(
            select(Role).where(Role.name == "admin")
        ).first()
        user_role = session.exec(
            select(Role).where(Role.name == "user")
        ).first()
        session.add(
            User(
                email=ADMIN_EMAIL,
                hashed_password="x",
                role="admin",
                role_id=admin_role.id,
                last_name="Админов",
                first_name="Админ",
            )
        )
        session.add(
            User(
                email=USER_EMAIL,
                hashed_password="x",
                role="user",
                role_id=user_role.id,
                last_name="Тестов",
                first_name="Пользователь",
            )
        )
        session.commit()
    yield


@pytest.fixture()
def client(fresh_db):
    """TestClient с подменённой сессией БД на тестовую."""

    def override_get_session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_session, None)


@pytest.fixture()
def db_session(fresh_db):
    """Сессия тестовой БД для прямой подготовки данных в тесте."""
    with Session(engine) as session:
        yield session


@pytest.fixture()
def admin_headers() -> dict[str, str]:
    return auth_headers(ADMIN_EMAIL)


@pytest.fixture()
def user_headers() -> dict[str, str]:
    return auth_headers(USER_EMAIL)
