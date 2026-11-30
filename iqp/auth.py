from __future__ import annotations

import bcrypt
from sqlalchemy import func, select

from iqp.models import AuditLog, User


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
