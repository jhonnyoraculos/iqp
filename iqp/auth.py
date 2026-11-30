from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
from sqlalchemy import delete, func, select

from iqp.models import AuditLog, RememberedSession, User


REMEMBER_LOGIN_DAYS = 30


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def user_count(session) -> int:
    return int(session.scalar(select(func.count(User.id))) or 0)


def create_user(session, username: str, password: str, profile: str = "administrador") -> User:
    username = username.strip().lower()
    if len(username) < 3 or len(password) < 8:
        raise ValueError("Usuário deve ter 3+ caracteres e senha 8+ caracteres.")
    if session.scalar(select(User).where(User.username == username)):
        raise ValueError("Usuário já cadastrado.")
    user = User(username=username, password_hash=hash_password(password), profile=profile)
    session.add(user)
    session.flush()
    session.add(AuditLog(user_id=user.id, action="criar", entity="usuario", entity_id=str(user.id)))
    session.commit()
    return user


def authenticate(session, username: str, password: str) -> User | None:
    user = session.scalar(select(User).where(User.username == username.strip().lower(), User.active.is_(True)))
    return user if user and verify_password(password, user.password_hash) else None


def hash_remember_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_remember_token(session, user_id: int) -> str:
    """Cria token aleatório; apenas seu hash é persistido no banco."""
    now = datetime.now(timezone.utc)
    session.execute(delete(RememberedSession).where(RememberedSession.expires_at < now))
    token = secrets.token_urlsafe(48)
    remembered = RememberedSession(
        user_id=user_id,
        token_hash=hash_remember_token(token),
        expires_at=now + timedelta(days=REMEMBER_LOGIN_DAYS),
    )
    session.add(remembered)
    session.flush()
    session.add(AuditLog(user_id=user_id, action="lembrar_login", entity="sessao", entity_id=str(remembered.id)))
    session.commit()
    return token


def authenticate_remember_token(session, token: str | None) -> User | None:
    if not token:
        return None
    now = datetime.now(timezone.utc)
    remembered = session.scalar(
        select(RememberedSession).where(
            RememberedSession.token_hash == hash_remember_token(token),
            RememberedSession.revoked.is_(False),
            RememberedSession.expires_at > now,
        )
    )
    if not remembered:
        return None
    return session.scalar(select(User).where(User.id == remembered.user_id, User.active.is_(True)))


def revoke_remember_token(session, token: str | None) -> None:
    if not token:
        return
    remembered = session.scalar(
        select(RememberedSession).where(RememberedSession.token_hash == hash_remember_token(token))
    )
    if remembered and not remembered.revoked:
        remembered.revoked = True
        session.add(AuditLog(user_id=remembered.user_id, action="sair", entity="sessao", entity_id=str(remembered.id)))
        session.commit()
