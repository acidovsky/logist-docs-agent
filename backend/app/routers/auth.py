"""Роутер регистрации, входа и текущего пользователя."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from jose import JWTError

from ..auth import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    hash_password,
    verify_password,
)
from ..database import get_session
from ..models import Role, User
from ..schemas import RefreshRequest, Token, UserCreate, UserLogin, UserRead

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
)
def register(payload: UserCreate, session: Session = Depends(get_session)) -> User:
    """Создать нового пользователя."""
    existing = session.exec(select(User).where(User.email == payload.email)).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )

    user = User(
        email=payload.email,
        hashed_password=hash_password(payload.password),
        last_name=(payload.last_name or "").strip(),
        first_name=(payload.first_name or "").strip(),
        middle_name=(payload.middle_name or "").strip(),
        position=(payload.position or "").strip(),
        phone=(payload.phone or "").strip(),
    )
    # Новый пользователь сразу получает базовую роль user, если она есть.
    default_role = session.exec(select(Role).where(Role.name == "user")).first()
    if default_role is not None:
        user.role_id = default_role.id
        user.role = default_role.name
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


@router.post("/login", response_model=Token)
def login(payload: UserLogin, session: Session = Depends(get_session)) -> Token:
    """Войти и получитьaccess-токен."""
    user = session.exec(select(User).where(User.email == payload.email)).first()
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token = create_access_token({"sub": user.email})
    refresh_token = create_refresh_token({"sub": user.email})
    return Token(
        access_token=access_token,
        token_type="bearer",
        refresh_token=refresh_token,
    )


@router.post("/refresh", response_model=Token)
def refresh(payload: RefreshRequest, session: Session = Depends(get_session)) -> Token:
    """Выдать новую пару токенов по refresh-токену (тихий перезаход)."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        decoded = decode_token(payload.refresh_token)
    except JWTError:
        raise credentials_exception
    if decoded.get("type") != "refresh":
        raise credentials_exception
    email = decoded.get("sub")
    if not isinstance(email, str):
        raise credentials_exception
    user = session.exec(select(User).where(User.email == email)).first()
    if user is None or not user.is_active:
        raise credentials_exception
    return Token(
        access_token=create_access_token({"sub": user.email}),
        token_type="bearer",
        refresh_token=create_refresh_token({"sub": user.email}),
    )


@router.get("/me", response_model=UserRead)
def me(current_user: User = Depends(get_current_user)) -> User:
    """Вернуть данные текущего пользователя."""
    return current_user
