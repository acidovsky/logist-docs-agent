"""Права доступа к сделкам и стартовые роли/статусы.

Правила этапа:
- admin видит и редактирует всё, обходя матрицу;
- владелец сделки (Deal.owner_id) видит и редактирует сделку;
- назначенный пользователь (Deal.assigned_to_id) видит и редактирует сделку;
- матрица «роль × статус» может дополнительно выдать view/edit;
- назначать сделку может только владелец или admin;
- удалять сделку может только владелец или admin.
"""

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlmodel import Session, select

from ..models import Deal, Role, RoleStatusAccess, Status, User

ADMIN_ROLE = "admin"
DEFAULT_ROLE = "user"
SYSTEM_STATUS_CODES = {"open", "complete"}
# Системный пользователь-владелец заказов, импортированных из Saby:
# показывает источник заказа; такой заказ не назначен никому,
# но назначить его может любой сотрудник (взять в работу).
SABY_SYSTEM_EMAIL = "saby@system.local"


def ensure_saby_system_user(session: Session) -> User:
    """Найти или создать системного пользователя Saby (idempotent)."""
    user = session.exec(
        select(User).where(User.email == SABY_SYSTEM_EMAIL)
    ).first()
    if user is not None:
        return user
    user_role = session.exec(
        select(Role).where(Role.name == DEFAULT_ROLE)
    ).first()
    user = User(
        email=SABY_SYSTEM_EMAIL,
        hashed_password="!",
        role=DEFAULT_ROLE,
        role_id=user_role.id if user_role is not None else None,
        last_name="Saby",
        first_name="",
    )
    session.add(user)
    session.flush()
    return user

# Воркфлоу Герца: код, название, порядок, цвет.
# open — заказ создан (ЭЗЗ; при экспедиторе перед ним ПЭ/ЭР),
# complete — финальное «Завершено» (код сохранён ради чек-листа).
WORKFLOW_STATUSES: list[tuple[str, str, int, str]] = [
    ("open", "Новый заказ", 10, "#f59e0b"),
    ("expeditor_docs", "Поручение и расписка экспедитора", 20, "#0ea5e9"),
    ("carrier_invited", "Перевозчик приглашён", 30, "#8b5cf6"),
    ("carrier_confirmed", "Перевозчик подтвердил", 40, "#6366f1"),
    ("approved", "Утверждено", 50, "#2563eb"),
    ("cargo_sent", "Груз отправлен", 60, "#0891b2"),
    ("cargo_accepted", "Груз принят перевозчиком", 70, "#059669"),
    ("unloading", "Выгрузка и принятие груза", 80, "#65a30d"),
    ("etrn_sent", "ЭТрН отправлен в Saby", 90, "#0d9488"),
    ("complete", "Завершено", 100, "#16a34a"),
]
_LEGACY_STATUS_NAMES = {"open": "Открыта", "complete": "Комплектная"}


@dataclass(frozen=True)
class DealPermissions:
    """Итоговые права пользователя на конкретную сделку."""

    can_view: bool
    can_edit: bool
    can_assign: bool


def get_role(user: User, session: Session) -> Role | None:
    """Найти роль пользователя: сначала по role_id, затем по строке role."""
    if user.role_id is not None:
        role = session.get(Role, user.role_id)
        if role is not None:
            return role
    return session.exec(select(Role).where(Role.name == user.role)).first()


def role_name(user: User, session: Session) -> str:
    """Имя роли пользователя с безопасным значением по умолчанию."""
    role = get_role(user, session)
    return role.name if role is not None else (user.role or DEFAULT_ROLE)


def is_admin(user: User, session: Session) -> bool:
    """Проверить, что пользователь администратор."""
    return role_name(user, session) == ADMIN_ROLE


def default_access(name: str) -> tuple[bool, bool]:
    """Права новой роли на новый статус по умолчанию.

    admin обходит матрицу, но строки для него тоже создаём — так матрица
    остаётся полной и предсказуемой. Обычный пользователь по умолчанию
    видит все сделки всех статусов, но не редактирует их.
    """
    if name == ADMIN_ROLE:
        return True, True
    if name == DEFAULT_ROLE:
        return True, False
    return False, False


def ensure_status_access(session: Session, status_row: Status) -> None:
    """Создать недостающие ячейки матрицы для нового статуса."""
    roles = session.exec(select(Role)).all()
    for role in roles:
        existing = session.get(RoleStatusAccess, (role.id, status_row.id))
        if existing is not None:
            continue
        can_view, can_edit = default_access(role.name)
        session.add(
            RoleStatusAccess(
                role_id=role.id,
                status_id=status_row.id,
                can_view=can_view,
                can_edit=can_edit,
            )
        )


def ensure_role_access(session: Session, role: Role) -> None:
    """Создать недостающие ячейки матрицы для новой роли."""
    statuses = session.exec(select(Status)).all()
    for status_row in statuses:
        existing = session.get(RoleStatusAccess, (role.id, status_row.id))
        if existing is not None:
            continue
        can_view, can_edit = default_access(role.name)
        session.add(
            RoleStatusAccess(
                role_id=role.id,
                status_id=status_row.id,
                can_view=can_view,
                can_edit=can_edit,
            )
        )


def get_permissions(user: User, deal: Deal, session: Session) -> DealPermissions:
    """Посчитать права пользователя на сделку."""
    name = role_name(user, session)
    if name == ADMIN_ROLE:
        return DealPermissions(can_view=True, can_edit=True, can_assign=True)

    is_owner = deal.owner_id == user.id
    is_assigned = deal.assigned_to_id == user.id
    can_view = is_owner or is_assigned
    can_edit = is_owner or is_assigned
    can_assign = is_owner
    # Заказ от Saby (владелец — системный пользователь) не назначен никому:
    # назначить его (взять в работу) может любой сотрудник.
    owner = session.get(User, deal.owner_id)
    if owner is not None and owner.email == SABY_SYSTEM_EMAIL:
        can_assign = True

    # Матрица дополняет базовые права владельца/назначенного.
    if not (can_view and can_edit):
        role = get_role(user, session)
        access = None
        if role is not None and deal.status_id is not None:
            access = session.get(RoleStatusAccess, (role.id, deal.status_id))
        if access is not None:
            can_view = can_view or access.can_view
            can_edit = can_edit or access.can_edit
        elif name == DEFAULT_ROLE:
            # Совместимость: обычный пользователь видит все сделки.
            can_view = True

    return DealPermissions(
        can_view=can_view,
        can_edit=can_edit,
        can_assign=can_assign,
    )


def find_deal(deal_id: int, session: Session, include_deleted: bool = False) -> Deal:
    """Найти сделку или вернуть 404 (удалённая в корзину — тоже 404)."""
    deal = session.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Deal not found",
        )
    if deal.deleted_at is not None and not include_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Заказ в корзине",
        )
    return deal


def require_view(deal_id: int, user: User, session: Session) -> Deal:
    """Сделка доступна для просмотра."""
    deal = find_deal(deal_id, session)
    if not get_permissions(user, deal, session).can_view:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет прав доступа к заказу",
        )
    return deal


def require_edit(deal_id: int, user: User, session: Session) -> Deal:
    """Сделку можно изменять."""
    deal = find_deal(deal_id, session)
    if not get_permissions(user, deal, session).can_edit:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Нет прав доступа к заказу",
        )
    return deal


def require_assign(deal_id: int, user: User, session: Session) -> Deal:
    """Сделку можно назначать другому пользователю."""
    deal = find_deal(deal_id, session)
    if not get_permissions(user, deal, session).can_assign:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Назначать заказ может только владелец или администратор",
        )
    return deal


def require_delete(deal_id: int, user: User, session: Session) -> Deal:
    """Удалять сделку может только владелец или администратор."""
    deal = find_deal(deal_id, session, include_deleted=True)
    if not (is_admin(user, session) or deal.owner_id == user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Удалять заказ может только владелец или администратор",
        )
    return deal


def seed_roles_statuses(session: Session) -> None:
    """Создать стартовые роли/статусы и заполнить ссылки у старых записей.

    Функция идемпотентна: повторный запуск ничего не дублирует и не меняет
    уже настроенные пользователем названия и цвета.
    """
    roles: dict[str, Role] = {
        role.name: role for role in session.exec(select(Role)).all()
    }
    if ADMIN_ROLE not in roles:
        roles[ADMIN_ROLE] = Role(
            name=ADMIN_ROLE,
            description="Администратор: полный доступ",
            is_system=True,
        )
        session.add(roles[ADMIN_ROLE])
    if DEFAULT_ROLE not in roles:
        roles[DEFAULT_ROLE] = Role(
            name=DEFAULT_ROLE,
            description="Обычный пользователь",
            is_system=True,
        )
        session.add(roles[DEFAULT_ROLE])

    statuses: dict[str, Status] = {
        row.code: row
        for row in session.exec(select(Status)).all()
        if row.code is not None
    }
    if "open" not in statuses:
        statuses["open"] = Status(
            name="Новый заказ",
            code="open",
            sort_order=10,
            color="#f59e0b",
        )
        session.add(statuses["open"])
    if "complete" not in statuses:
        statuses["complete"] = Status(
            name="Завершено",
            code="complete",
            sort_order=100,
            color="#16a34a",
        )
        session.add(statuses["complete"])

    # Расширение воркфлоу: промежуточные статусы между ЭЗЗ и «Завершено».
    # Порядок системных статусов приводим к схеме перевозки; названия
    # старых системных статусов обновляем только если их не меняли вручную.
    for code, name, sort_order, color in WORKFLOW_STATUSES:
        row = statuses.get(code)
        if row is None:
            row = Status(name=name, code=code, sort_order=sort_order, color=color)
            session.add(row)
            statuses[code] = row
            continue
        if row.sort_order != sort_order:
            row.sort_order = sort_order
        if _LEGACY_STATUS_NAMES.get(code) == row.name:
            row.name = name
        session.add(row)
    session.commit()

    # Освежаем словари после commit — у новых записей появились id.
    roles = {role.name: role for role in session.exec(select(Role)).all()}
    statuses = {
        row.code: row
        for row in session.exec(select(Status)).all()
        if row.code is not None
    }
    default_role = roles[DEFAULT_ROLE]

    # Старые пользователи: role_id из строки role, неизвестные роли → user.
    for user in session.exec(select(User)).all():
        desired = roles.get(user.role) or default_role
        if user.role_id != desired.id:
            user.role_id = desired.id
        if user.role != desired.name:
            user.role = desired.name
        session.add(user)

    # Старые сделки: status_id из технического зеркала status.
    for deal in session.exec(select(Deal)).all():
        if deal.status_id is not None:
            continue
        deal.status_id = (
            statuses["complete"].id
            if deal.status == "complete"
            else statuses["open"].id
        )
        session.add(deal)
    session.commit()

    # Полная матрица для всех ролей и статусов, включая кастомные.
    for role in session.exec(select(Role)).all():
        ensure_role_access(session, role)
    session.commit()

    # Системный владелец импортированных из Saby заказов.
    ensure_saby_system_user(session)
    session.commit()
