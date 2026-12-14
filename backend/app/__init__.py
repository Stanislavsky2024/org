"""Application factory Flask-приложения «Битва за регионы: Культурный десант»."""

from __future__ import annotations

from flask import Flask, jsonify
from flask_cors import CORS

from app.api.admin_routes import admin_bp
from app.api.public_routes import public_bp
from app.config import Config
from app.extensions import db, socketio
from app.game.engine import GameEngine
from app.game.runtime import GameError
from app.sockets.handlers import register_socket_handlers


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    CORS(
        app,
        resources={r"/api/*": {"origins": app.config.get("CORS_ORIGINS", "*")}},
        supports_credentials=True,
    )

    db.init_app(app)

    socketio_kwargs: dict = {
        "cors_allowed_origins": app.config.get("CORS_ORIGINS", "*"),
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

    return app
