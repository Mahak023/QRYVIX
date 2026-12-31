"""Authentication service with scrypt password hashing and HS256 JWT tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
from pydantic import BaseModel, Field

from qryvix.config import Settings, get_settings

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_JWT_ALGORITHM = "HS256"


class AuthenticatedUser(BaseModel):
    """Public representation of an authenticated user or isolated guest session."""

    user_id: str
    email: str
    display_name: str
    is_guest: bool = False
    created_at: str = ""


class AuthTokenResponse(BaseModel):
    """JWT login/register/guest response contract."""

    access_token: str
    token_type: str = Field(default="bearer")
    expires_in_seconds: int
    user: AuthenticatedUser


def hash_password(password: str) -> str:
    """Hash a password with scrypt and a fresh random 16-byte salt."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    salt = uuid.uuid4().bytes
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(derived).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${hash_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    try:
        algo, n_s, r_s, p_s, salt_b64, hash_b64 = stored_hash.split("$")
        if algo != "scrypt":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(hash_b64.encode("ascii"))
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


class AuthStore:
    """SQLite-backed user accounts store for persistent local/container deployment."""

    def __init__(self, db_path: Path | None = None, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.db_path = db_path or self.settings.auth_db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    is_guest INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )

    def create_token(self, user: AuthenticatedUser) -> AuthTokenResponse:
        now = datetime.now(tz=UTC)
        expire_minutes = self.settings.jwt_expire_minutes
        exp = now + timedelta(minutes=expire_minutes)
        payload: dict[str, Any] = {
            "sub": user.user_id,
            "email": user.email,
            "display_name": user.display_name,
            "is_guest": user.is_guest,
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
            "jti": str(uuid.uuid4()),
        }
        secret = self.settings.resolve_jwt_secret()
        token = jwt.encode(payload, secret, algorithm=_JWT_ALGORITHM)
        return AuthTokenResponse(
            access_token=token,
            expires_in_seconds=expire_minutes * 60,
            user=user,
        )

    def verify_token(self, token: str) -> AuthenticatedUser:
        secret = self.settings.resolve_jwt_secret()
        payload = jwt.decode(token, secret, algorithms=[_JWT_ALGORITHM])
        user_id = str(payload.get("sub") or "").strip()
        if not user_id:
            raise jwt.InvalidTokenError("Missing subject claim.")
        return AuthenticatedUser(
            user_id=user_id,
            email=str(payload.get("email") or ""),
            display_name=str(payload.get("display_name") or "User"),
            is_guest=bool(payload.get("is_guest", False)),
        )

    def register(self, email: str, password: str, display_name: str) -> AuthTokenResponse:
        clean_email = email.strip().lower()
        clean_name = (display_name or clean_email.split("@")[0]).strip()[:60]
        if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
            raise ValueError("Please provide a valid email address.")
        pw_hash = hash_password(password)
        user_id = f"usr-{uuid.uuid4().hex}"
        now = datetime.now(tz=UTC).isoformat()

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT 1 FROM users WHERE email = ?", (clean_email,)
            ).fetchone()
            if existing:
                raise ValueError("An account with this email already exists.")
            conn.execute(
                """
                INSERT INTO users (user_id, email, display_name, password_hash, is_guest, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (user_id, clean_email, clean_name, pw_hash, now),
            )

        user = AuthenticatedUser(
            user_id=user_id,
            email=clean_email,
            display_name=clean_name,
            is_guest=False,
            created_at=now,
        )
        return self.create_token(user)

    def login(self, email: str, password: str) -> AuthTokenResponse:
        clean_email = email.strip().lower()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT user_id, email, display_name, password_hash, is_guest, created_at
                FROM users WHERE email = ?
                """,
                (clean_email,),
            ).fetchone()
        if not row or not verify_password(password, str(row["password_hash"])):
            raise PermissionError("Invalid email or password.")
        user = AuthenticatedUser(
            user_id=str(row["user_id"]),
            email=str(row["email"]),
            display_name=str(row["display_name"]),
            is_guest=bool(row["is_guest"]),
            created_at=str(row["created_at"]),
        )
        return self.create_token(user)

    def create_guest_session(self, label: str = "Demo Analyst") -> AuthTokenResponse:
        """Issue an isolated temporary guest identity so evaluators can explore safely."""
        guest_id = f"guest-{uuid.uuid4().hex}"
        clean_label = (label or "Demo Analyst").strip()[:40]
        now = datetime.now(tz=UTC).isoformat()
        user = AuthenticatedUser(
            user_id=guest_id,
            email=f"{guest_id[:14]}@guest.qryvix.local",
            display_name=clean_label,
            is_guest=True,
            created_at=now,
        )
        return self.create_token(user)
