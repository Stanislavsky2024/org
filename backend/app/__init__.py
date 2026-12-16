"""Application factory Flask-приложения «Гонка за регионами»."""

from __future__ import annotations

import gzip
import json
import logging
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify
from flask_cors import CORS

from app.api.admin_routes import admin_bp
from app.api.public_routes import public_bp
from app.config import Config, parse_cors_origins
from app.extensions import db, socketio
from app.game.engine import GameEngine
from app.game.runtime import GameError
from app.sockets.handlers import register_socket_handlers

logger = logging.getLogger(__name__)
DEFAULT_QUESTIONS_SEED_PATH = Path(__file__).resolve().parent / "data" / "questions_seed.json.gz"


def seed_questions_if_empty(seed_path: Path | None = None) -> int:
    """Автоматически наполняет таблицу questions из questions_seed.json.gz, если БД пуста."""
    from app.models import Question, compute_text_hash

    if db.session.query(Question.id).count() > 0:
        return 0

    path = seed_path or DEFAULT_QUESTIONS_SEED_PATH
    if not path.is_file():
        logger.warning("Файл сида вопросов не найден: %s", path)
        return 0

    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            raw_items = json.load(fh)
    else:
        with path.open("r", encoding="utf-8") as fh:
            raw_items = json.load(fh)

    if not isinstance(raw_items, list) or not raw_items:
        return 0

    mappings = []
    for item in raw_items:
        text = str(item["text"])
        mappings.append(
            {
                "region_id": str(item["region_id"]),
                "category": str(item.get("category", "geography")),
                "text": text,
                "options_json": list(item["options"]),
                "correct_index": int(item["correct_index"]),
                "text_hash": str(item.get("text_hash") or compute_text_hash(text)),
            }
        )

    db.session.bulk_insert_mappings(Question, mappings)
    db.session.commit()
    logger.info("Автозагрузка вопросов завершена: добавлено %d вопросов из %s", len(mappings), path.name)
    return len(mappings)


def _build_socketio_cors_allowed_origins(configured: str | list[str] | None):
    """Разрешает явные CORS_ORIGINS, '*' и same-origin запросы за reverse-proxy (Traefik/Nginx)."""
    if configured is None:
        return None
    if isinstance(configured, str):
        parsed = parse_cors_origins(configured)
        if parsed == "*":
            return "*"
        allowed_set = set(parsed)
    else:
        normalized = [str(item).strip().rstrip("/") for item in configured if str(item).strip()]
        if "*" in normalized:
            return "*"
        allowed_set = set(normalized)

    def _extract_hostname(host_header: str) -> str:
        raw_host = (host_header or "").split(",")[0].strip().lower()
        if not raw_host:
            return ""
        # Разбираем через urlparse, чтобы корректно отбросить порт (:80, :443, :8080) и обработать IPv6
        parsed_host = urlparse(f"http://{raw_host}")
        return (parsed_host.hostname or "").lower()

    def _is_origin_allowed(origin: str | None, environ: dict | None = None) -> bool:
        if not origin:
            return True
        norm_origin = origin.strip().rstrip("/")
        if norm_origin in allowed_set:
            return True
        if isinstance(environ, dict):
            origin_host = (urlparse(norm_origin).hostname or "").lower()
            if origin_host:
                req_hosts = {
                    _extract_hostname(environ.get("HTTP_HOST", "")),
                    _extract_hostname(environ.get("HTTP_X_FORWARDED_HOST", "")),
                }
                req_hosts.discard("")
                if origin_host in req_hosts:
                    return True
        return False

    return _is_origin_allowed


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    cors_origins = app.config.get("CORS_ORIGINS", "*")
    CORS(
        app,
        resources={r"/api/*": {"origins": cors_origins}},
        supports_credentials=True,
    )

    db.init_app(app)

    socketio_kwargs: dict = {
        "cors_allowed_origins": _build_socketio_cors_allowed_origins(cors_origins),
        "async_mode": app.config.get("SOCKETIO_ASYNC_MODE", "threading"),
    }
    if app.config.get("REDIS_URL"):
        socketio_kwargs["message_queue"] = app.config["REDIS_URL"]
    socketio.init_app(app, **socketio_kwargs)

    # Импорт моделей для регистрации таблиц SQLAlchemy
    from app import models  # noqa: F401

    app.extensions["game_engine"] = GameEngine(app)

    app.register_blueprint(public_bp)
    app.register_blueprint(admin_bp)
    register_socket_handlers(socketio)

    @app.errorhandler(GameError)
    def handle_game_error(err: GameError):
        return jsonify({"error": err.code, "message": err.message}), err.status_code

    with app.app_context():
        db.create_all()
        if not app.config.get("TESTING") or app.config.get("AUTO_SEED_QUESTIONS"):
            seed_questions_if_empty()

    return app
