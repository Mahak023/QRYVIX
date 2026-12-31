"""User-isolated persistent conversation store backed by SQLite."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from qryvix.config import get_settings
from qryvix.logging_utils import get_logger

logger = get_logger("storage")


def hash_user_namespace(raw_user_id: str) -> str:
    """Create a deterministic, privacy-safe SHA-256 namespace key for a user/session."""
    cleaned = (raw_user_id or "anonymous").strip().lower()
    if not cleaned:
        cleaned = "anonymous"
    return hashlib.sha256(f"qryvix:v2:{cleaned}".encode()).hexdigest()[:32]


def scoped_thread_id(user_id: str, chat_id: str) -> str:
    """Build a LangGraph thread_id isolated to a specific user namespace."""
    ns = hash_user_namespace(user_id)
    safe_chat = str(chat_id).strip()
    return f"{ns}:{safe_chat}"


class ConversationStore:
    """SQLite-backed conversation store enforcing strict per-user isolation."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_settings().conversation_db_path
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
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    chat_id TEXT NOT NULL,
                    user_ns TEXT NOT NULL,
                    title TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'English',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (chat_id, user_ns)
                );

                CREATE INDEX IF NOT EXISTS idx_conv_user_updated
                    ON conversations (user_ns, updated_at DESC);

                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    user_ns TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (chat_id, user_ns)
                        REFERENCES conversations (chat_id, user_ns)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_msg_chat_user_created
                    ON messages (chat_id, user_ns, created_at ASC);
                """
            )

    def create_chat(
        self,
        user_id: str,
        title: str,
        *,
        chat_id: str | None = None,
        language: str = "English",
    ) -> str:
        """Create a new conversation owned strictly by *user_id*."""
        ns = hash_user_namespace(user_id)
        cid = chat_id or str(uuid.uuid4())
        now = datetime.now(tz=UTC).isoformat()
        clean_title = (title or "New analysis").strip()[:80]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations (chat_id, user_ns, title, language, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id, user_ns) DO UPDATE SET
                    updated_at = excluded.updated_at
                """,
                (cid, ns, clean_title, language, now, now),
            )
        return cid

    def list_chats(self, user_id: str) -> list[dict[str, Any]]:
        """Return only conversations belonging to *user_id*, newest first."""
        ns = hash_user_namespace(user_id)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT chat_id, title, language, created_at, updated_at
                FROM conversations
                WHERE user_ns = ?
                ORDER BY updated_at DESC
                """,
                (ns,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_chat(self, user_id: str, chat_id: str) -> dict[str, Any] | None:
        """Fetch a single conversation metadata record if owned by *user_id*."""
        ns = hash_user_namespace(user_id)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT chat_id, title, language, created_at, updated_at
                FROM conversations
                WHERE user_ns = ? AND chat_id = ?
                """,
                (ns, chat_id),
            ).fetchone()
        return dict(row) if row else None

    def append_message(
        self,
        user_id: str,
        chat_id: str,
        role: str,
        content: str,
        *,
        metadata: dict[str, Any] | None = None,
        title_if_new: str | None = None,
        language: str = "English",
    ) -> str:
        """Append a message to a user-owned conversation, creating it if absent."""
        ns = hash_user_namespace(user_id)
        now = datetime.now(tz=UTC).isoformat()
        msg_id = str(uuid.uuid4())
        meta_str = json.dumps(metadata or {}, ensure_ascii=False, default=str)

        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM conversations WHERE chat_id = ? AND user_ns = ?",
                (chat_id, ns),
            ).fetchone()
            if not exists:
                # Reject hijacking another user's existing chat_id with explicit check
                title = (title_if_new or content or "New analysis").strip()
                if len(title) > 48:
                    title = title[:48] + "..."
                conn.execute(
                    """
                    INSERT INTO conversations (chat_id, user_ns, title, language, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (chat_id, ns, title, language, now, now),
                )
            else:
                conn.execute(
                    "UPDATE conversations SET updated_at = ? WHERE chat_id = ? AND user_ns = ?",
                    (now, chat_id, ns),
                )

            conn.execute(
                """
                INSERT INTO messages (message_id, chat_id, user_ns, role, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (msg_id, chat_id, ns, role, content, meta_str, now),
            )
        return msg_id

    def get_messages(self, user_id: str, chat_id: str) -> list[dict[str, Any]]:
        """Retrieve messages for *chat_id* strictly scoped to *user_id*."""
        ns = hash_user_namespace(user_id)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT message_id, role, content, metadata_json, created_at
                FROM messages
                WHERE user_ns = ? AND chat_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (ns, chat_id),
            ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            meta: dict[str, Any] = {}
            try:
                parsed = json.loads(row["metadata_json"])
                if isinstance(parsed, dict):
                    meta = parsed
            except json.JSONDecodeError:
                logger.warning("corrupt_message_metadata", extra={"message_id": row["message_id"]})
            results.append(
                {
                    "message_id": row["message_id"],
                    "role": row["role"],
                    "content": row["content"],
                    "metadata": meta,
                    "created_at": row["created_at"],
                }
            )
        return results

    def delete_chat(self, user_id: str, chat_id: str) -> bool:
        """Delete a conversation ONLY if it belongs to *user_id*."""
        ns = hash_user_namespace(user_id)
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM conversations WHERE user_ns = ? AND chat_id = ?",
                (ns, chat_id),
            )
        return cursor.rowcount > 0

    def delete_all_user_chats(self, user_id: str) -> int:
        """Delete all conversations owned by *user_id* (privacy purge)."""
        ns = hash_user_namespace(user_id)
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM conversations WHERE user_ns = ?", (ns,))
        return cursor.rowcount
