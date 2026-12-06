"""Authentication: bcrypt-hashed passwords, roles (user/admin)."""
import re

import bcrypt
from sqlalchemy import select

from . import config
from .db import User, session_scope

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _check(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def _public(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role}


def register_user(name: str, email: str, password: str) -> dict:
    name, email = name.strip(), email.strip().lower()
    if not name or not EMAIL_RE.match(email):
        raise ValueError("Please enter your name and a valid email.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if config.ALLOWED_EMAIL_DOMAIN and not email.endswith("@" + config.ALLOWED_EMAIL_DOMAIN):
        raise ValueError(f"Registration is limited to @{config.ALLOWED_EMAIL_DOMAIN} emails.")
    with session_scope() as s:
        if s.scalar(select(User).where(User.email == email)):
            raise ValueError("An account with this email already exists.")
        user = User(name=name, email=email, password_hash=_hash(password), role="user")
        s.add(user)
        s.flush()
        return _public(user)


def authenticate(email: str, password: str) -> dict | None:
    with session_scope() as s:
        user = s.scalar(select(User).where(User.email == email.strip().lower()))
        if user and _check(password, user.password_hash):
            return _public(user)
    return None


def ensure_admin() -> None:
    """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD (idempotent)."""
    if not (config.ADMIN_EMAIL and config.ADMIN_PASSWORD):
        return
    with session_scope() as s:
        user = s.scalar(select(User).where(User.email == config.ADMIN_EMAIL))
        if user is None:
            s.add(User(name="Administrator", email=config.ADMIN_EMAIL,
                       password_hash=_hash(config.ADMIN_PASSWORD), role="admin"))
        elif user.role != "admin":
            user.role = "admin"
