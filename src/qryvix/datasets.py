"""Per-user isolated dataset registry and multi-format CSV/XLSX/XLS ingestion."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from qryvix.config import Settings, get_settings
from qryvix.logging_utils import get_logger
from qryvix.storage import hash_user_namespace

logger = get_logger("datasets")

ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".csv", ".xlsx", ".xls"})
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB safety cap

_DATASET_DUCKDB_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def get_dataset_lock(db_path: Path) -> threading.Lock:
    """Return a per-DuckDB-file thread lock to avoid Windows/concurrent handle locks."""
    key = str(db_path.resolve())
    with _LOCKS_GUARD:
        lock = _DATASET_DUCKDB_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _DATASET_DUCKDB_LOCKS[key] = lock
        return lock


def sanitize_column_name(raw: Any, idx: int, seen: set[str]) -> str:
    """Normalize arbitrary CSV/Excel header into a clean SQL-safe snake_case identifier."""
    text = str(raw if raw is not None else "").strip().lower()
    if not text or text.startswith("unnamed:"):
        text = f"col_{idx + 1}"
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    if not text:
        text = f"col_{idx + 1}"
    if text[0].isdigit():
        text = f"c_{text}"
    base = text[:56]
    candidate = base
    suffix = 2
    while candidate in seen:
        candidate = f"{base}_{suffix}"
        suffix += 1
    seen.add(candidate)
    return candidate


def sanitize_table_name(raw: str, seen: set[str]) -> str:
    """Convert an Excel sheet name into a safe SQL table identifier."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    if not cleaned:
        cleaned = "sheet"
    name = f"sheet_{cleaned[:40]}"
    if name in ("sheet_data", "sheet_raw_data"):
        name = f"{name}_extra"
    candidate = name
    idx = 2
    while candidate in seen:
        candidate = f"{name}_{idx}"
        idx += 1
    seen.add(candidate)
    return candidate


def read_uploaded_dataframe(file_path: Path) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Read CSV, XLSX, or XLS into (primary_df, extra_sheet_dfs)."""
    ext = file_path.suffix.lower()
    if ext == ".csv":
        # Try UTF-8-SIG first, then latin-1 fallback for messy real-world CSVs
        last_err: Exception | None = None
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                df = pd.read_csv(file_path, encoding=enc, low_memory=False)
                if df.empty and len(df.columns) == 0:
                    raise ValueError("Uploaded CSV file has no columns or data.")
                return df, {}
            except UnicodeDecodeError as exc:
                last_err = exc
                continue
        raise ValueError(f"Unable to decode CSV file encoding: {last_err}")

    if ext in (".xlsx", ".xls"):
        from typing import Literal

        engine: Literal["openpyxl", "xlrd"] = "openpyxl" if ext == ".xlsx" else "xlrd"
        try:
            with pd.ExcelFile(file_path, engine=engine) as xl:
                if not xl.sheet_names:
                    raise ValueError("Excel workbook contains no sheets.")
                # Choose the sheet with the most non-empty cells as primary
                sheets: dict[str, pd.DataFrame] = {}
                for sheet_name in xl.sheet_names:
                    sheets[str(sheet_name)] = pd.read_excel(xl, sheet_name=sheet_name)
        except ImportError as exc:
            raise ValueError(f"Excel engine '{engine}' is not installed for {ext} files.") from exc

        non_empty = [(n, d) for n, d in sheets.items() if len(d.columns) > 0]
        if not non_empty:
            raise ValueError("Uploaded Excel file contains no readable columns.")
        primary_name, primary_df = max(
            non_empty, key=lambda pair: pair[1].shape[0] * pair[1].shape[1]
        )
        extras: dict[str, pd.DataFrame] = {}
        seen_tables: set[str] = {"data", "raw_data"}
        for s_name, s_df in non_empty:
            if s_name == primary_name:
                continue
            extras[sanitize_table_name(s_name, seen_tables)] = s_df
        return primary_df, extras

    raise ValueError(f"Unsupported file format '{ext}'. Upload .csv, .xlsx, or .xls.")


def clean_column_headers(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, str]]:
    """Return a copy of *df* with SQL-safe headers and a {clean: original} mapping."""
    seen: set[str] = set()
    mapping: dict[str, str] = {}
    new_cols: list[str] = []
    for idx, col in enumerate(df.columns):
        safe = sanitize_column_name(col, idx, seen)
        new_cols.append(safe)
        mapping[safe] = str(col)
    out = df.copy()
    out.columns = pd.Index(new_cols)
    return out, mapping


class DatasetRegistry:
    """SQLite-backed per-user dataset registry managing isolated DuckDB workspaces."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_directories()
        self.db_path = (self.settings.state_dir / "datasets.db").resolve()
        self.storage_root = (self.settings.state_dir / "datasets").resolve()
        self.storage_root.mkdir(parents=True, exist_ok=True)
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
                CREATE TABLE IF NOT EXISTS datasets (
                    dataset_id TEXT NOT NULL,
                    user_ns TEXT NOT NULL,
                    name TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    file_ext TEXT NOT NULL,
                    file_size_bytes INTEGER NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'uploading',
                    progress_pct INTEGER NOT NULL DEFAULT 0,
                    stage_message TEXT NOT NULL DEFAULT 'Queued',
                    error_message TEXT,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    raw_rows INTEGER NOT NULL DEFAULT 0,
                    clean_rows INTEGER NOT NULL DEFAULT 0,
                    raw_cols INTEGER NOT NULL DEFAULT 0,
                    clean_cols INTEGER NOT NULL DEFAULT 0,
                    tables_json TEXT NOT NULL DEFAULT '["data","raw_data"]',
                    column_map_json TEXT NOT NULL DEFAULT '{}',
                    cleaning_version INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (dataset_id, user_ns)
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_datasets_user_updated
                    ON datasets (user_ns, updated_at DESC)
                """
            )

    def dataset_dir(self, user_id: str, dataset_id: str) -> Path:
        ns = hash_user_namespace(user_id)
        safe_id = re.sub(r"[^a-zA-Z0-9_\-]", "", dataset_id)
        return (self.storage_root / ns / safe_id).resolve()

    def paths_for(self, user_id: str, dataset_id: str, file_ext: str = ".csv") -> dict[str, Path]:
        base = self.dataset_dir(user_id, dataset_id)
        return {
            "dir": base,
            "original": base / f"original{file_ext.lower()}",
            "cleaned_csv": base / "cleaned.csv",
            "duckdb": base / "dataset.duckdb",
            "analysis_json": base / "analysis_report.json",
            "cleaning_json": base / "cleaning_report.json",
        }

    def create_dataset(
        self,
        user_id: str,
        filename: str,
        content: bytes,
        *,
        display_name: str | None = None,
    ) -> dict[str, Any]:
        """Validate and persist an uploaded file into a brand-new isolated dataset workspace."""
        if not content:
            raise ValueError("Uploaded file is empty.")
        if len(content) > MAX_UPLOAD_BYTES:
            raise ValueError(
                f"File exceeds maximum allowed size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB."
            )

        safe_filename = Path(filename or "dataset.csv").name
        ext = Path(safe_filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise ValueError(
                f"Unsupported file format '{ext}'. Please upload a .csv, .xlsx, or .xls file."
            )

        dataset_id = f"ds-{uuid.uuid4().hex[:12]}"
        ns = hash_user_namespace(user_id)
        file_sha = hashlib.sha256(content).hexdigest()[:16]
        now = datetime.now(tz=UTC).isoformat()
        clean_name = (display_name or Path(safe_filename).stem).strip()[:80] or "Uploaded Dataset"

        p = self.paths_for(user_id, dataset_id, ext)
        p["dir"].mkdir(parents=True, exist_ok=True)
        p["original"].write_bytes(content)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO datasets (
                    dataset_id, user_ns, name, original_filename, file_ext,
                    file_size_bytes, file_sha256, status, progress_pct,
                    stage_message, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'uploading', 10, 'File saved — preparing ingestion', ?, ?)
                """,
                (dataset_id, ns, clean_name, safe_filename, ext, len(content), file_sha, now, now),
            )

        logger.info(
            "dataset_created",
            extra={"dataset_id": dataset_id, "ext": ext, "size_bytes": len(content)},
        )
        record = self.get_dataset(user_id, dataset_id)
        assert record is not None
        return record

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["tables"] = json.loads(d.pop("tables_json", '["data","raw_data"]'))
        d["column_map"] = json.loads(d.pop("column_map_json", "{}"))
        d["cancel_requested"] = bool(d.get("cancel_requested", 0))
        d.pop("user_ns", None)
        return d

    def list_datasets(self, user_id: str) -> list[dict[str, Any]]:
        ns = hash_user_namespace(user_id)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM datasets
                WHERE user_ns = ?
                ORDER BY updated_at DESC
                """,
                (ns,),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_dataset(self, user_id: str, dataset_id: str) -> dict[str, Any] | None:
        ns = hash_user_namespace(user_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM datasets WHERE user_ns = ? AND dataset_id = ?",
                (ns, dataset_id),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def update_status(
        self,
        user_id: str,
        dataset_id: str,
        *,
        status: str | None = None,
        progress_pct: int | None = None,
        stage_message: str | None = None,
        error_message: str | None = None,
        clear_error: bool = False,
        raw_rows: int | None = None,
        clean_rows: int | None = None,
        raw_cols: int | None = None,
        clean_cols: int | None = None,
        tables: list[str] | None = None,
        column_map: dict[str, str] | None = None,
        cleaning_version: int | None = None,
        cancel_requested: bool | None = None,
    ) -> None:
        ns = hash_user_namespace(user_id)
        sets: list[str] = ["updated_at = ?"]
        params: list[Any] = [datetime.now(tz=UTC).isoformat()]

        def _add(col: str, val: Any) -> None:
            sets.append(f"{col} = ?")
            params.append(val)

        if status is not None:
            _add("status", status)
        if progress_pct is not None:
            _add("progress_pct", max(0, min(100, int(progress_pct))))
        if stage_message is not None:
            _add("stage_message", stage_message)
        if error_message is not None:
            _add("error_message", error_message)
        elif clear_error:
            _add("error_message", None)
        if raw_rows is not None:
            _add("raw_rows", int(raw_rows))
        if clean_rows is not None:
            _add("clean_rows", int(clean_rows))
        if raw_cols is not None:
            _add("raw_cols", int(raw_cols))
        if clean_cols is not None:
            _add("clean_cols", int(clean_cols))
        if tables is not None:
            _add("tables_json", json.dumps(tables))
        if column_map is not None:
            _add("column_map_json", json.dumps(column_map))
        if cleaning_version is not None:
            _add("cleaning_version", int(cleaning_version))
        if cancel_requested is not None:
            _add("cancel_requested", 1 if cancel_requested else 0)

        params.extend([ns, dataset_id])
        with self._connect() as conn:
            conn.execute(
                f"UPDATE datasets SET {', '.join(sets)} WHERE user_ns = ? AND dataset_id = ?",  # nosec B608 - fixed internal column list
                tuple(params),
            )

    def is_cancelled(self, user_id: str, dataset_id: str) -> bool:
        ds = self.get_dataset(user_id, dataset_id)
        return bool(ds and ds.get("cancel_requested"))

    def delete_dataset(self, user_id: str, dataset_id: str) -> bool:
        ds = self.get_dataset(user_id, dataset_id)
        if not ds:
            return False
        ns = hash_user_namespace(user_id)
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM datasets WHERE user_ns = ? AND dataset_id = ?",
                (ns, dataset_id),
            )
        ds_dir = self.dataset_dir(user_id, dataset_id)
        if ds_dir.exists():
            with suppress(Exception):
                shutil.rmtree(ds_dir)
        return cur.rowcount > 0

    def materialize_duckdb(
        self,
        duckdb_path: Path,
        raw_df: pd.DataFrame,
        clean_df: pd.DataFrame,
        extra_tables: dict[str, pd.DataFrame] | None = None,
    ) -> list[str]:
        """Atomically write raw_data, active cleaned `data`, and extra sheets into dataset.duckdb."""
        duckdb_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = duckdb_path.with_suffix(".duckdb.tmp")
        if tmp_path.exists():
            tmp_path.unlink()

        table_names = ["data", "raw_data"]
        lock = get_dataset_lock(duckdb_path)
        with lock:
            conn = duckdb.connect(str(tmp_path))
            try:
                conn.register("_raw_df", raw_df)
                conn.execute('CREATE OR REPLACE TABLE "raw_data" AS SELECT * FROM _raw_df')
                conn.unregister("_raw_df")

                conn.register("_clean_df", clean_df)
                conn.execute('CREATE OR REPLACE TABLE "data" AS SELECT * FROM _clean_df')
                conn.unregister("_clean_df")

                for t_name, t_df in (extra_tables or {}).items():
                    safe_t = re.sub(r"[^a-zA-Z0-9_]", "", t_name)
                    if not safe_t or safe_t in ("data", "raw_data"):
                        continue
                    conn.register("_extra_df", t_df)
                    conn.execute(
                        f'CREATE OR REPLACE TABLE "{safe_t}" AS SELECT * FROM _extra_df'  # nosec B608 - sanitized table identifier
                    )
                    conn.unregister("_extra_df")
                    table_names.append(safe_t)
            except Exception:
                conn.close()
                if tmp_path.exists():
                    tmp_path.unlink()
                raise
            else:
                conn.close()
            tmp_path.replace(duckdb_path)
        return table_names

    def save_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
        tmp.replace(path)

    def load_json(self, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None
