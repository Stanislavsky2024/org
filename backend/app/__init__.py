"""Application factory Flask-приложения «Битва за регионы: Культурный десант»."""

from __future__ import annotations

from flask import Flask, jsonify
from flask_cors import CORS

from app.config import Config
from app.extensions import db, socketio
from app.game.graph import get_region_graph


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

    @app.get("/api/health")
    def health():
        questions_count = db.session.query(models.Question.id).count()
        return jsonify({"status": "ok", "questions_count": questions_count})

    @app.get("/api/regions")
    def list_regions():
        graph = get_region_graph()
        return jsonify({"regions": graph.to_list()})

    with app.app_context():
        db.create_all()

    return app
