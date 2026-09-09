# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse, unquote


TABLE_NAME = "app_json_documents"
_disabled_reason = None
_disabled_url = None


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "").strip()


def _refresh_disabled_state(url=None) -> str:
    global _disabled_reason, _disabled_url
    url = database_url() if url is None else url
    if not url or (_disabled_url is not None and _disabled_url != url):
        _disabled_reason = None
        _disabled_url = None
    return url


def is_configured() -> bool:
    return bool(_refresh_disabled_state())


def is_enabled() -> bool:
    url = _refresh_disabled_state()
    return bool(url) and not _disabled_reason


def disabled_reason():
    _refresh_disabled_state()
    return _disabled_reason or ""


def database_kind(url=None) -> str:
    url = _refresh_disabled_state(database_url() if url is None else url)
    if not url:
        return "file"
    scheme = urlparse(url).scheme.lower()
    if scheme.startswith("sqlite"):
        return "sqlite"
    if scheme in ("postgres", "postgresql"):
        return "postgres"
    return "unknown"


def check_available() -> bool:
    url = _refresh_disabled_state()
    if not url or _disabled_reason:
        return False

    try:
        kind = database_kind(url)
        if kind == "sqlite":
            conn = _sqlite_connect(url)
            try:
                conn.execute("SELECT 1")
            finally:
                conn.close()
        elif kind == "postgres":
            with _postgres_connect(url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
        else:
            raise RuntimeError(f"Unsupported DATABASE_URL scheme: {urlparse(url).scheme or 'missing'}")
        return True
    except Exception as exc:
        _disable(url, exc)
        return False


def _disable(url, exc):
    global _disabled_reason, _disabled_url
    _disabled_reason = f"{exc.__class__.__name__}: {str(exc).splitlines()[0]}"
    _disabled_url = url


def document_key(path, data_dir=None) -> str:
    source = Path(path).resolve()
    if data_dir is not None:
        try:
            return source.relative_to(Path(data_dir).resolve()).as_posix()
        except ValueError:
            pass
    return source.name


def load_document(path, data_dir=None):
    url = _refresh_disabled_state()
    if not url or _disabled_reason:
        return None

    key = document_key(path, data_dir)
    try:
        kind = database_kind(url)
        if kind == "sqlite":
            return _load_sqlite(url, key)
        if kind == "postgres":
            return _load_postgres(url, key)
        raise RuntimeError(f"Unsupported DATABASE_URL scheme: {urlparse(url).scheme or 'missing'}")
    except Exception as exc:
        _disable(url, exc)
        return None


def save_document(path, data, data_dir=None) -> bool:
    url = _refresh_disabled_state()
    if not url or _disabled_reason:
        return False

    key = document_key(path, data_dir)
    try:
        kind = database_kind(url)
        if kind == "sqlite":
            _save_sqlite(url, key, data)
        elif kind == "postgres":
            _save_postgres(url, key, data)
        else:
            raise RuntimeError(f"Unsupported DATABASE_URL scheme: {urlparse(url).scheme or 'missing'}")
        return True
    except Exception as exc:
        _disable(url, exc)
        return False


def ensure_document(path, default, data_dir=None, file_loader=None):
    if load_document(path, data_dir) is not None:
        return

    seed = default
    if file_loader is not None:
        seed = file_loader(path, default)
    save_document(path, seed, data_dir)


def _sqlite_path(url: str) -> str:
    parsed = urlparse(url)
    if parsed.path in ("", "/:memory:"):
        return ":memory:"
    if parsed.netloc:
        return unquote(f"//{parsed.netloc}{parsed.path}")
    return unquote(parsed.path)


def _sqlite_connect(url: str):
    conn = sqlite3.connect(_sqlite_path(url))
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    return conn


def _load_sqlite(url: str, key: str):
    conn = _sqlite_connect(url)
    try:
        row = conn.execute(f"SELECT value FROM {TABLE_NAME} WHERE key = ?", (key,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return json.loads(row[0])


def _save_sqlite(url: str, key: str, data):
    payload = json.dumps(data, ensure_ascii=False)
    conn = _sqlite_connect(url)
    try:
        conn.execute(
            f"""
            INSERT INTO {TABLE_NAME} (key, value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = CURRENT_TIMESTAMP
            """,
            (key, payload),
        )
        conn.commit()
    finally:
        conn.close()


def _postgres_connect(url: str):
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("DATABASE_URL is set, but psycopg is not installed") from exc

    conn = psycopg.connect(_postgres_url(url), prepare_threshold=None)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
                key TEXT PRIMARY KEY,
                value JSONB NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()
    return conn


def _postgres_url(url: str) -> str:
    parsed = urlparse(url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params.setdefault("sslmode", "require")
    return urlunparse(parsed._replace(query=urlencode(params)))


def _load_postgres(url: str, key: str):
    with _postgres_connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT value FROM {TABLE_NAME} WHERE key = %s", (key,))
            row = cur.fetchone()
    if row is None:
        return None
    return row[0]


def _save_postgres(url: str, key: str, data):
    from psycopg.types.json import Jsonb

    with _postgres_connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {TABLE_NAME} (key, value, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = NOW()
                """,
                (key, Jsonb(data)),
            )
        conn.commit()
