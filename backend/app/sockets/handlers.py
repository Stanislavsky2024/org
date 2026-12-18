"""Обработчики Socket.IO событий (раздел 5 docs/PROTOCOL.md)."""

from __future__ import annotations

from flask import current_app, request
from flask_socketio import SocketIO, emit, join_room, leave_room

from app.auth import verify_admin_token
from app.game.engine import GameEngine, get_game_engine
from app.game.runtime import GameError, SocketSession

def _emit_error(code: str, message: str) -> None:
    emit("room:error", {"code": code, "message": message}, to=request.sid)


def _require_player_session(engine: GameEngine) -> SocketSession:
    session = engine.registry.get_session(request.sid)
    if session is None:
        raise GameError("UNAUTHORIZED", "Сначала выполните room:join", 401)
    if session.role != "player" or session.player_id is None:
        raise GameError("FORBIDDEN", "Действие доступно только игрокам", 403)
    return session


def register_socket_handlers(sio: SocketIO) -> None:
    """Идемпотентная регистрация всех Socket.IO обработчиков на текущем сервере SocketIO."""
    server = getattr(sio, "server", None)
    if server is not None and getattr(server, "_game_handlers_bound", False):
        return
    if server is not None:
        setattr(server, "_game_handlers_bound", True)

    @sio.on("room:join")
    def on_room_join(data=None):
        try:
            if not isinstance(data, dict):
                raise GameError("VALIDATION_ERROR", "Ожидается JSON-объект для room:join", 400)

            engine = get_game_engine(current_app)
            sid = request.sid
            prev_session = engine.registry.get_session(sid)

            room_code = data.get("room_code", "")
            role = data.get("role", "")
            player_token = data.get("player_token")
            admin_token = data.get("admin_token")
            admin_verified = verify_admin_token(admin_token) if role == "admin" else False

            session, snapshot, active_q, kgd_score = engine.authenticate_socket_join(
                sid=sid,
                room_code=room_code,
                role=role,
                player_token=player_token,
                admin_verified=admin_verified,
            )

            # Отписываемся от прежней комнаты/команды, если сокет переподключается
            if prev_session is not None:
                if prev_session.room_code != session.room_code:
                    leave_room(engine.room_channel(prev_session.room_code))
                if prev_session.team_id is not None and (
                    prev_session.room_code != session.room_code
                    or prev_session.team_id != session.team_id
                ):
                    leave_room(engine.team_channel(prev_session.room_code, prev_session.team_id))

            join_room(engine.room_channel(session.room_code))
            if session.role == "player" and session.team_id is not None:
                join_room(engine.team_channel(session.room_code, session.team_id))

            emit("room:state", snapshot, to=sid)
            if active_q is not None:
                if active_q.get("mode") == "kaliningrad":
                    emit("kaliningrad:question", active_q, to=sid)
                else:
                    emit("question:assigned", active_q, to=sid)
            if kgd_score is not None:
                emit("kaliningrad:team_score", kgd_score, to=sid)
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("lobby:select_team")
    def on_lobby_select_team(data=None):
        try:
            if not isinstance(data, dict) or "team_id" not in data:
                raise GameError("VALIDATION_ERROR", "Ожидается поле team_id", 400)
            engine = get_game_engine(current_app)
            session = _require_player_session(engine)

            old_team_id, new_team_id, _ = engine.select_team(
                session.room_code,
                session.player_id,
                data.get("team_id"),
            )
            if old_team_id != new_team_id:
                if old_team_id is not None:
                    leave_room(engine.team_channel(session.room_code, old_team_id))
                if new_team_id is not None:
                    join_room(engine.team_channel(session.room_code, new_team_id))
                engine.registry.update_session_team(request.sid, new_team_id)
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("selection:vote")
    def on_selection_vote(data=None):
        try:
            if not isinstance(data, dict):
                raise GameError("VALIDATION_ERROR", "Ожидается поле region_id", 400)
            engine = get_game_engine(current_app)
            session = _require_player_session(engine)
            engine.vote_starting_region(
                session.room_code,
                session.player_id,
                data.get("region_id"),
            )
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("region:enter")
    def on_region_enter(data=None):
        try:
            if not isinstance(data, dict):
                raise GameError("VALIDATION_ERROR", "Ожидается поле region_id", 400)
            engine = get_game_engine(current_app)
            session = _require_player_session(engine)
            engine.enter_region(
                session.room_code,
                session.player_id,
                data.get("region_id"),
                preferred_sid=request.sid,
            )
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("region:leave")
    def on_region_leave(data=None):
        try:
            region_id = data.get("region_id") if isinstance(data, dict) else None
            engine = get_game_engine(current_app)
            session = _require_player_session(engine)
            engine.leave_region(
                session.room_code,
                session.player_id,
                region_id,
                preferred_sid=request.sid,
            )
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("question:answer")
    def on_question_answer(data=None):
        try:
            if not isinstance(data, dict):
                raise GameError("VALIDATION_ERROR", "Ожидаются поля attempt_id и option_index", 400)
            engine = get_game_engine(current_app)
            session = _require_player_session(engine)
            engine.answer_question(
                session.room_code,
                session.player_id,
                data.get("attempt_id"),
                data.get("option_index"),
                preferred_sid=request.sid,
            )
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("kaliningrad:enter")
    def on_kaliningrad_enter(data=None):
        try:
            engine = get_game_engine(current_app)
            session = _require_player_session(engine)
            engine.enter_kaliningrad(
                session.room_code,
                session.player_id,
                preferred_sid=request.sid,
            )
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("kaliningrad:answer")
    def on_kaliningrad_answer(data=None):
        try:
            if not isinstance(data, dict):
                raise GameError("VALIDATION_ERROR", "Ожидаются поля attempt_id и option_index", 400)
            engine = get_game_engine(current_app)
            session = _require_player_session(engine)
            engine.answer_kaliningrad(
                session.room_code,
                session.player_id,
                data.get("attempt_id"),
                data.get("option_index"),
                preferred_sid=request.sid,
            )
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("forfeit_question")
    def on_forfeit_question(data=None):
        try:
            payload = data if isinstance(data, dict) else {}
            engine = get_game_engine(current_app)
            session = _require_player_session(engine)
            raw_qid = payload.get("question_id")
            qid = raw_qid if isinstance(raw_qid, int) and not isinstance(raw_qid, bool) else None
            raw_aid = payload.get("attempt_id")
            aid = raw_aid if isinstance(raw_aid, str) and raw_aid.strip() else None
            engine.forfeit_question(
                session.room_code,
                session.player_id,
                attempt_id=aid,
                question_id=qid,
                reason=str(payload.get("reason") or "left_page"),
                preferred_sid=request.sid,
            )
        except GameError as err:
            _emit_error(err.code, err.message)

    @sio.on("disconnect")
    def on_disconnect():
        engine = get_game_engine(current_app)
        engine.handle_socket_disconnect(request.sid)
