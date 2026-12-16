"""Конфигурация приложения (чтение .env, выбор БД и async_mode для Socket.IO)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


def _default_sqlite_uri() -> str:
    instance_dir = BACKEND_DIR / "instance"
    instance_dir.mkdir(parents=True, exist_ok=True)
    db_path = (instance_dir / "game.db").resolve()
    return f"sqlite:///{db_path.as_posix()}"


def _normalize_database_url(raw_url: str | None) -> str:
    if not raw_url:
        return _default_sqlite_uri()
    if raw_url.startswith("postgres://"):
        return raw_url.replace("postgres://", "postgresql+psycopg://", 1)
    if raw_url.startswith("sqlite:///") and not raw_url.startswith("sqlite:///:memory:"):
        rel_or_abs = raw_url[len("sqlite:///") :]
        db_file = Path(rel_or_abs)
        if not db_file.is_absolute():
            db_file = (BACKEND_DIR / db_file).resolve()
        db_file.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{db_file.as_posix()}"
    return raw_url


def resolve_async_mode(configured: str | None = None) -> str:
    """Автовыбор async_mode: eventlet на VPS (Python 3.11/3.12), иначе threading (Python 3.13 / локально)."""
    mode = (configured or os.getenv("SOCKETIO_ASYNC_MODE", "auto")).strip().lower()
    if mode and mode != "auto":
        return mode
    if sys.version_info < (3, 13):
        try:
            import eventlet  # noqa: F401

            return "eventlet"
        except Exception:
            pass
    return "threading"


def parse_cors_origins(raw: str | None) -> str | list[str]:
    """Парсит CORS_ORIGINS из строки: поддерживает '*' и убирает хвостовые '/'."""
    value = (raw if raw is not None else "http://localhost:5173,http://127.0.0.1:5173").strip()
    if not value:
        return []
    origins = [item.strip().rstrip("/") for item in value.split(",") if item.strip()]
    if "*" in origins:
        return "*"
    return origins


class Config:
    SECRET_KEY: str = os.getenv("SECRET_KEY", "dev-secret-change-in-production")
    ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "admin123")
    ADMIN_TOKEN_MAX_AGE: int = int(os.getenv("ADMIN_TOKEN_MAX_AGE", "43200"))
    WRONG_ANSWER_COOLDOWN_SECONDS: int = int(os.getenv("WRONG_ANSWER_COOLDOWN_SECONDS", "20"))
    KALININGRAD_COOLDOWN_SECONDS: int = int(os.getenv("KALININGRAD_COOLDOWN_SECONDS", "10"))

    SQLALCHEMY_DATABASE_URI: str = _normalize_database_url(os.getenv("DATABASE_URL"))
    SQLALCHEMY_TRACK_MODIFICATIONS: bool = False

    CORS_ORIGINS: str | list[str] = parse_cors_origins(os.getenv("CORS_ORIGINS"))
    REDIS_URL: str | None = os.getenv("REDIS_URL") or None
    SOCKETIO_ASYNC_MODE: str = resolve_async_mode(os.getenv("SOCKETIO_ASYNC_MODE", "auto"))

    DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
    DEEPSEEK_BASE_URL: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    DEEPSEEK_MODEL: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
