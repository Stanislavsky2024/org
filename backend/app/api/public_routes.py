"""Публичные и служебные REST-эндпоинты (раздел 3.1 docs/PROTOCOL.md)."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from app.extensions import db
from app.game.engine import get_game_engine
from app.game.graph import get_region_graph
from app.game.runtime import GameError
from app.models import Question

public_bp = Blueprint("public_api", __name__, url_prefix="/api")


@public_bp.get("/health")
def health():
    questions_count = db.session.query(Question.id).count()
    return jsonify({"status": "ok", "questions_count": questions_count}), 200


@public_bp.get("/regions")
def list_regions():
    graph = get_region_graph()
    return jsonify({"regions": graph.to_list()}), 200


@public_bp.get("/rooms/<code>")
def get_room(code: str):
    engine = get_game_engine(current_app)
    snapshot = engine.get_room_snapshot(code)
    return jsonify({"room": snapshot}), 200


@public_bp.post("/rooms/<code>/join")
def join_room(code: str):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise GameError("VALIDATION_ERROR", "Ожидается JSON-объект с first_name и last_name", 400)

    first_name = data.get("first_name")
    last_name = data.get("last_name")
    engine = get_game_engine(current_app)
    player_dict, snapshot = engine.join_room_player(code, first_name, last_name)
    return jsonify({"player": player_dict, "room": snapshot}), 201


@public_bp.get("/rooms/<code>/me")
def get_me(code: str):
    token = request.headers.get("X-Player-Token")
    engine = get_game_engine(current_app)
    payload = engine.get_player_me(code, token)
    return jsonify(payload), 200
