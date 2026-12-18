"""Административные REST-эндпоинты (раздел 3.2 docs/PROTOCOL.md)."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from app.auth import issue_admin_token, require_admin, verify_admin_password
from app.game.engine import get_game_engine
from app.game.runtime import GameError

admin_bp = Blueprint("admin_api", __name__, url_prefix="/api/admin")


@admin_bp.post("/login")
def admin_login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise GameError("VALIDATION_ERROR", "Ожидается JSON-объект с полем password", 400)
    password = data.get("password")
    if not isinstance(password, str) or not verify_admin_password(password):
        raise GameError("UNAUTHORIZED", "Неверный пароль администратора", 401)
    token, expires_in = issue_admin_token()
    return jsonify({"token": token, "expires_in": expires_in}), 200


@admin_bp.get("/rooms")
@require_admin
def list_rooms():
    engine = get_game_engine(current_app)
    rooms = engine.list_rooms()
    return jsonify({"rooms": rooms}), 200


@admin_bp.post("/rooms")
@require_admin
def create_room():
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise GameError("VALIDATION_ERROR", "Некорректный формат тела запроса", 400)

    engine = get_game_engine(current_app)
    snapshot = engine.create_room(
        team_count=data.get("team_count", 4),
        max_players_per_team=data.get("max_players_per_team", 5),
        scale_length=data.get("scale_length", 3),
        duration_minutes=data.get("duration_minutes", 20),
    )
    code = snapshot["code"]
    return (
        jsonify(
            {
                "room": snapshot,
                "join_path": f"/room/{code}",
                "projector_path": f"/projector/{code}",
            }
        ),
        201,
    )


@admin_bp.get("/rooms/<code>")
@require_admin
def get_room(code: str):
    engine = get_game_engine(current_app)
    snapshot = engine.get_room_snapshot(code)
    return jsonify({"room": snapshot}), 200


@admin_bp.delete("/rooms/<code>")
@require_admin
def delete_room(code: str):
    engine = get_game_engine(current_app)
    result = engine.delete_room(code)
    return jsonify(result), 200


@admin_bp.post("/rooms/<code>/players/<int:player_id>/kick")
@require_admin
def kick_player(code: str, player_id: int):
    engine = get_game_engine(current_app)
    result = engine.kick_player(code, player_id)
    return jsonify(result), 200


@admin_bp.post("/rooms/<code>/start-selection")
@require_admin
def start_selection(code: str):
    engine = get_game_engine(current_app)
    snapshot = engine.start_selection(code)
    return jsonify({"room": snapshot}), 200


@admin_bp.post("/rooms/<code>/start-game")
@require_admin
def start_game(code: str):
    engine = get_game_engine(current_app)
    snapshot = engine.start_game(code)
    return jsonify({"room": snapshot}), 200


@admin_bp.post("/rooms/<code>/start-kaliningrad")
@require_admin
def start_kaliningrad(code: str):
    engine = get_game_engine(current_app)
    snapshot = engine.start_kaliningrad(code)
    return jsonify({"room": snapshot}), 200


@admin_bp.post("/rooms/<code>/finish")
@require_admin
def finish_room(code: str):
    engine = get_game_engine(current_app)
    result = engine.finish_game(code, reason="admin")
    return jsonify({"room": result["room"]}), 200
