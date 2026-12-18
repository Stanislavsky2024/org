"""Потокобезопасный игровой движок «Гонка за регионами»."""

from __future__ import annotations

import math
import random
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Callable

from flask import Flask
from sqlalchemy import func

from app.extensions import db, socketio
from app.game.control_scale import (
    ScaleState,
    apply_scale_step,
    build_scale_cells,
    is_scale_damaged,
)
from app.game.graph import KALININGRAD_ID, RegionGraph, get_region_graph
from app.game.runtime import (
    ActiveAttempt,
    GameError,
    RoomRuntime,
    RuntimeRegistry,
    SocketSession,
    TimerHandle,
    ensure_utc,
    format_iso_utc,
    utcnow,
)
from app.models import (
    TEAM_PALETTE,
    GameEvent,
    Player,
    Question,
    Room,
    RoomRegion,
    Team,
    TeamUsedQuestion,
    generate_room_code,
)

MAX_TEAMS_PER_REGION = 2
MAX_PLAYERS_PER_TEAM_IN_REGION = 2
MIN_START_BFS_DISTANCE = 2
RECENT_EVENTS_LIMIT = 50


class GameEngine:
    """Авторитетный серверный движок игры с per-room RLock и управлением таймерами."""

    def __init__(
        self,
        app: Flask,
        graph: RegionGraph | None = None,
        clock: Callable[[], datetime] = utcnow,
        rng: random.Random | None = None,
    ) -> None:
        self.app = app
        self.graph: RegionGraph = graph or get_region_graph()
        self.clock: Callable[[], datetime] = clock
        self.rng: random.Random = rng or random.Random()
        self.registry = RuntimeRegistry()

    # ------------------------------------------------------------------
    # Конфигурация и вспомогательные методы
    # ------------------------------------------------------------------

    def now(self) -> datetime:
        return ensure_utc(self.clock()) or utcnow()

    @property
    def selection_discussion_seconds(self) -> int:
        return int(self.app.config.get("SELECTION_DISCUSSION_SECONDS", 20))

    @property
    def question_timeout_seconds(self) -> int:
        return int(self.app.config.get("QUESTION_TIMEOUT_SECONDS", 30))

    @property
    def wrong_answer_cooldown_seconds(self) -> int:
        return int(self.app.config.get("WRONG_ANSWER_COOLDOWN_SECONDS", 20))

    @property
    def kaliningrad_cooldown_seconds(self) -> int:
        return int(self.app.config.get("KALININGRAD_COOLDOWN_SECONDS", 10))

    @property
    def kaliningrad_duration_seconds(self) -> int:
        return int(self.app.config.get("KALININGRAD_DURATION_SECONDS", 60))

    @staticmethod
    def _cooldown_fields(cooldown_until: datetime | None, now: datetime) -> tuple[int, str | None]:
        now_utc = ensure_utc(now) or utcnow()
        cd_utc = ensure_utc(cooldown_until)
        if cd_utc is not None and cd_utc > now_utc:
            secs = max(1, int(math.ceil((cd_utc - now_utc).total_seconds())))
            return secs, format_iso_utc(cd_utc)
        return 0, None

    @property
    def background_timers_enabled(self) -> bool:
        return bool(self.app.config.get("ENABLE_BACKGROUND_TIMERS", True))

    def shutdown(self) -> None:
        """Останавливает все активные таймеры и очищает in-memory состояние."""
        self.registry.shutdown_all()

    @staticmethod
    def room_channel(room_code: str) -> str:
        return f"room:{room_code.strip().upper()}"

    @staticmethod
    def team_channel(room_code: str, team_id: int) -> str:
        return f"room:{room_code.strip().upper()}:team:{team_id}"

    def _emit(self, event: str, payload: dict, *, to: str) -> None:
        try:
            socketio.emit(event, payload, to=to)
        except Exception:
            # В юнит-тестах без активного Socket.IO клиента emit может быть неинициализирован
            pass

    def _emit_to_room(self, room_code: str, event: str, payload: dict) -> None:
        self._emit(event, payload, to=self.room_channel(room_code))

    def _emit_to_team(self, room_code: str, team_id: int, event: str, payload: dict) -> None:
        self._emit(event, payload, to=self.team_channel(room_code, team_id))

    def _emit_to_player(
        self,
        runtime: RoomRuntime,
        player_id: int,
        event: str,
        payload: dict,
        *,
        preferred_sid: str | None = None,
    ) -> None:
        sids = runtime.get_player_sids(player_id)
        if preferred_sid and preferred_sid not in sids:
            sids = [preferred_sid, *sids]
        for sid in sids:
            self._emit(event, payload, to=sid)

    def _schedule_timer(self, delay_seconds: float, fn: Callable[[], None]) -> TimerHandle | None:
        if not self.background_timers_enabled:
            return None

        def _wrapped() -> None:
            try:
                with self.app.app_context():
                    fn()
            except Exception:
                # Безопасная защита от гонки с teardown приложения в тестах
                pass

        return TimerHandle(delay_seconds, _wrapped).start()

    def _get_room_or_raise(self, room_code: str) -> Room:
        code = (room_code or "").strip().upper()
        room = db.session.query(Room).filter_by(code=code).first()
        if room is None:
            raise GameError("NOT_FOUND", f"Комната {code} не найдена", 404)
        return room

    def _get_player_or_raise(self, room: Room, player_id: int) -> Player:
        player = db.session.query(Player).filter_by(id=player_id, room_id=room.id).first()
        if player is None:
            raise GameError("NOT_FOUND", "Игрок не найден в комнате", 404)
        return player

    def _get_player_by_token_or_raise(self, room: Room, token: str | None) -> Player:
        if not token or not isinstance(token, str):
            raise GameError("UNAUTHORIZED", "Отсутствует токен игрока", 401)
        player = (
            db.session.query(Player)
            .filter_by(room_id=room.id, session_token=token.strip())
            .first()
        )
        if player is None:
            raise GameError("UNAUTHORIZED", "Недействительный токен игрока", 401)
        return player

    def _add_event(
        self,
        room: Room,
        event_type: str,
        message: str,
        payload: dict | None = None,
    ) -> GameEvent:
        ev = GameEvent(
            room_id=room.id,
            event_type=event_type,
            message=message,
            payload_json=payload or {},
            created_at=self.now(),
        )
        db.session.add(ev)
        db.session.flush()
        return ev

    @staticmethod
    def _serialize_event(ev: GameEvent) -> dict:
        return {
            "id": ev.id,
            "event_type": ev.event_type,
            "message": ev.message,
            "payload": ev.payload_json or {},
            "created_at": format_iso_utc(ev.created_at),
        }

    # ------------------------------------------------------------------
    # Сериализация состояния (<RoomSnapshot>, регионы, команды, лидерборд)
    # ------------------------------------------------------------------

    def _serialize_region(
        self,
        rr: RoomRegion,
        scale_length: int,
        runtime: RoomRuntime,
    ) -> dict:
        battle = runtime.region_battles.get(rr.region_id)
        duel = (
            battle.to_duel_dict(rr.owner_team_id)
            if battle is not None
            else {"is_active": False, "teams": [], "attacker_team_id": None, "slots": {}}
        )
        return {
            "owner_team_id": rr.owner_team_id,
            "scale_team_id": rr.scale_team_id,
            "scale_value": rr.scale_value,
            "scale_cells": build_scale_cells(rr.scale_team_id, rr.scale_value, scale_length),
            "is_locked": rr.is_locked,
            "duel": duel,
        }

    def _serialize_teams(
        self,
        room: Room,
        region_rows: list[RoomRegion] | None = None,
    ) -> list[dict]:
        rows = (
            region_rows
            if region_rows is not None
            else db.session.query(RoomRegion).filter_by(room_id=room.id).all()
        )
        counts: Counter[int] = Counter()
        for rr in rows:
            if rr.owner_team_id is not None:
                counts[rr.owner_team_id] += 1

        total_regions = len(self.graph)
        teams = (
            db.session.query(Team)
            .filter_by(room_id=room.id)
            .order_by(Team.slot_index.asc())
            .all()
        )
        players_by_team: dict[int, list[Player]] = {t.id: [] for t in teams}
        all_players = (
            db.session.query(Player)
            .filter_by(room_id=room.id)
            .order_by(Player.id.asc())
            .all()
        )
        for p in all_players:
            if p.team_id is not None and p.team_id in players_by_team:
                players_by_team[p.team_id].append(p)

        serialized: list[dict] = []
        for t in teams:
            team_players = players_by_team.get(t.id, [])
            r_count = counts.get(t.id, 0)
            r_percent = round(r_count * 100.0 / total_regions, 1) if total_regions > 0 else 0.0
            top_sorted = sorted(team_players, key=lambda p: (-p.correct_answers, p.id))[:3]
            serialized.append(
                {
                    "id": t.id,
                    "slot_index": t.slot_index,
                    "name": t.name,
                    "color": t.color,
                    "start_region_id": t.start_region_id,
                    "start_region_locked": t.start_region_locked,
                    "is_eliminated": t.is_eliminated,
                    "regions_count": r_count,
                    "regions_percent": r_percent,
                    "players": [
                        {
                            "id": p.id,
                            "first_name": p.first_name,
                            "last_name": p.last_name,
                            "correct_answers": p.correct_answers,
                        }
                        for p in team_players
                    ],
                    "top_players": [
                        {
                            "id": p.id,
                            "first_name": p.first_name,
                            "last_name": p.last_name,
                            "correct_answers": p.correct_answers,
                        }
                        for p in top_sorted
                    ],
                }
            )
        return serialized

    def _serialize_votes_by_team(self, runtime: RoomRuntime) -> dict[str, dict[str, list[int]]]:
        result: dict[str, dict[str, list[int]]] = {}
        for team_id, player_votes in sorted(runtime.selection_votes.items()):
            by_region: dict[str, list[int]] = {}
            for player_id, region_id in player_votes.items():
                by_region.setdefault(region_id, []).append(player_id)
            if by_region:
                result[str(team_id)] = {
                    rid: sorted(pids) for rid, pids in sorted(by_region.items())
                }
        return result

    def _is_voting_open(self, room: Room, now: datetime) -> bool:
        if room.status != "starting_selection":
            return False
        ends_at = ensure_utc(room.selection_discussion_ends_at)
        if ends_at is None:
            return True
        return now >= ends_at

    def _locked_start_region_ids(self, room: Room) -> list[str]:
        teams = db.session.query(Team).filter_by(room_id=room.id, start_region_locked=True).all()
        return [t.start_region_id for t in teams if t.start_region_id]

    def _serialize_kaliningrad_scores(self, room: Room) -> list[dict]:
        teams = (
            db.session.query(Team)
            .filter_by(room_id=room.id)
            .order_by(Team.slot_index.asc())
            .all()
        )
        # Учитываем команды, которые реально играли (не выбыли пустыми в лобби / либо имеют очки)
        eligible = [
            t for t in teams if (not t.is_eliminated) or t.kaliningrad_score > 0 or t.start_region_locked
        ]
        max_dt = datetime.max.replace(tzinfo=timezone.utc)
        ranked = sorted(
            eligible,
            key=lambda t: (
                -t.kaliningrad_score,
                ensure_utc(t.kaliningrad_last_score_at) or max_dt,
                t.slot_index,
            ),
        )
        return [
            {
                "team_id": t.id,
                "name": t.name,
                "color": t.color,
                "score": t.kaliningrad_score,
            }
            for t in ranked
        ]

    def _build_snapshot_unlocked(self, room: Room, runtime: RoomRuntime) -> dict:
        now = self.now()
        region_rows = db.session.query(RoomRegion).filter_by(room_id=room.id).all()
        regions_map = {
            rr.region_id: self._serialize_region(rr, room.scale_length, runtime)
            for rr in region_rows
        }
        teams_list = self._serialize_teams(room, region_rows)

        unassigned = (
            db.session.query(Player)
            .filter_by(room_id=room.id, team_id=None)
            .order_by(Player.id.asc())
            .all()
        )

        locked_ids = self._locked_start_region_ids(room)
        blocked_ids = sorted(
            self.graph.blocked_start_regions(locked_ids, min_distance=MIN_START_BFS_DISTANCE)
        )

        recent_events = (
            db.session.query(GameEvent)
            .filter_by(room_id=room.id)
            .order_by(GameEvent.id.desc())
            .limit(RECENT_EVENTS_LIMIT)
            .all()
        )

        kaliningrad_result: dict | None = None
        if room.kaliningrad_status == "finished":
            kaliningrad_result = {
                "winner_team_id": room.kaliningrad_winner_team_id,
                "scores": self._serialize_kaliningrad_scores(room),
            }

        return {
            "code": room.code,
            "status": room.status,
            "server_time": format_iso_utc(now),
            "config": {
                "team_count": room.team_count,
                "max_players_per_team": room.max_players_per_team,
                "scale_length": room.scale_length,
                "duration_seconds": room.duration_seconds,
            },
            "timers": {
                "selection_discussion_ends_at": format_iso_utc(room.selection_discussion_ends_at),
                "game_started_at": format_iso_utc(room.game_started_at),
                "game_ends_at": format_iso_utc(room.game_ends_at),
                "kaliningrad_status": room.kaliningrad_status,
                "kaliningrad_ends_at": format_iso_utc(room.kaliningrad_ends_at),
            },
            "teams": teams_list,
            "unassigned_players": [
                {
                    "id": p.id,
                    "first_name": p.first_name,
                    "last_name": p.last_name,
                }
                for p in unassigned
            ],
            "regions": regions_map,
            "selection": {
                "voting_open": self._is_voting_open(room, now),
                "blocked_region_ids": blocked_ids,
                "votes_by_team": self._serialize_votes_by_team(runtime),
            },
            "events": [self._serialize_event(ev) for ev in recent_events],
            "kaliningrad_result": kaliningrad_result,
        }

    def _build_leaderboard_unlocked(self, room: Room, finished_at: datetime) -> dict:
        region_rows = db.session.query(RoomRegion).filter_by(room_id=room.id).all()
        teams_data = self._serialize_teams(room, region_rows)

        # Суммарные правильные ответы команды для тай-брейка при равном числе регионов
        def _team_correct_sum(t: dict) -> int:
            return sum(p["correct_answers"] for p in t["players"])

        ranked = sorted(
            teams_data,
            key=lambda t: (
                -t["regions_count"],
                t["is_eliminated"],
                -_team_correct_sum(t),
                t["slot_index"],
            ),
        )
        leaderboard_teams = []
        for idx, t in enumerate(ranked, start=1):
            leaderboard_teams.append(
                {
                    "rank": idx,
                    "team_id": t["id"],
                    "name": t["name"],
                    "color": t["color"],
                    "regions_count": t["regions_count"],
                    "regions_percent": t["regions_percent"],
                    "is_eliminated": t["is_eliminated"],
                    "top_players": t["top_players"],
                }
            )
        return {
            "finished_at": format_iso_utc(finished_at),
            "teams": leaderboard_teams,
        }

    # ------------------------------------------------------------------
    # Административные операции и публичные REST-методы
    # ------------------------------------------------------------------

    def list_rooms(self) -> list[dict]:
        rooms = (
            db.session.query(Room)
            .order_by(Room.created_at.desc(), Room.id.desc())
            .all()
        )
        counts_rows = (
            db.session.query(Player.room_id, func.count(Player.id))
            .group_by(Player.room_id)
            .all()
        )
        counts_map = {rid: cnt for rid, cnt in counts_rows}
        return [
            {
                "code": r.code,
                "status": r.status,
                "team_count": r.team_count,
                "max_players_per_team": r.max_players_per_team,
                "scale_length": r.scale_length,
                "duration_seconds": r.duration_seconds,
                "players_count": counts_map.get(r.id, 0),
                "created_at": format_iso_utc(r.created_at),
            }
            for r in rooms
        ]

    def create_room(
        self,
        *,
        team_count: int = 4,
        max_players_per_team: int = 5,
        scale_length: int = 3,
        duration_minutes: int = 20,
    ) -> dict:
        if not isinstance(team_count, int) or isinstance(team_count, bool) or not (2 <= team_count <= len(TEAM_PALETTE)):
            raise GameError(
                "VALIDATION_ERROR",
                f"Количество команд должно быть от 2 до {len(TEAM_PALETTE)}",
                400,
            )
        if not isinstance(max_players_per_team, int) or isinstance(max_players_per_team, bool) or not (1 <= max_players_per_team <= 50):
            raise GameError(
                "VALIDATION_ERROR",
                "Лимит игроков в команде должен быть от 1 до 50",
                400,
            )
        if not isinstance(scale_length, int) or isinstance(scale_length, bool) or not (1 <= scale_length <= 10):
            raise GameError(
                "VALIDATION_ERROR",
                "Длина шкалы контроля должна быть от 1 до 10",
                400,
            )
        if not isinstance(duration_minutes, int) or isinstance(duration_minutes, bool) or not (1 <= duration_minutes <= 180):
            raise GameError(
                "VALIDATION_ERROR",
                "Длительность игры должна быть от 1 до 180 минут",
                400,
            )

        code = generate_room_code(6)
        while db.session.query(Room.id).filter_by(code=code).first() is not None:
            code = generate_room_code(6)

        room = Room(
            code=code,
            status="lobby",
            team_count=team_count,
            max_players_per_team=max_players_per_team,
            scale_length=scale_length,
            duration_seconds=duration_minutes * 60,
            created_at=self.now(),
        )
        db.session.add(room)
        db.session.flush()

        for idx in range(team_count):
            name, color = TEAM_PALETTE[idx]
            db.session.add(
                Team(
                    room_id=room.id,
                    slot_index=idx,
                    name=name,
                    color=color,
                )
            )

        for region_id in self.graph.region_ids:
            db.session.add(
                RoomRegion(
                    room_id=room.id,
                    region_id=region_id,
                    owner_team_id=None,
                    scale_team_id=None,
                    scale_value=0,
                    is_locked=False,
                )
            )

        db.session.commit()

        runtime = self.registry.get_room(room.code)
        with runtime.lock:
            snapshot = self._build_snapshot_unlocked(room, runtime)
        return snapshot

    def get_room_snapshot(self, room_code: str) -> dict:
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            return self._build_snapshot_unlocked(room, runtime)

    def delete_room(self, room_code: str) -> dict:
        """Удаляет комнату, все связанные игровые сущности и останавливает её таймеры (таблица questions не затрагивается)."""
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            room_id = room.id
            runtime.cancel_all_timers()
            runtime.active_attempts.clear()
            runtime.player_cooldowns.clear()
            runtime.region_battles.clear()
            runtime.selection_votes.clear()

            # Явно удаляем TeamUsedQuestion (в SQLite без PRAGMA foreign_keys=ON каскад FK не сработает)
            db.session.query(TeamUsedQuestion).filter_by(room_id=room_id).delete(
                synchronize_session=False
            )
            db.session.delete(room)
            db.session.commit()

        payload = {
            "deleted": True,
            "code": code,
            "message": f"Комната {code} удалена администратором",
        }
        self._emit_to_room(code, "room:deleted", {"code": code, "message": payload["message"]})
        self.registry.remove_room(code)
        return payload

    def kick_player(self, room_code: str, player_id: int) -> dict:
        """Удаляет игрока из комнаты, команды, активного региона и дуэли (без бана)."""
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        region_updates: list[dict] = []
        kicked_sids: list[str] = []
        old_team_id: int | None = None

        with runtime.lock:
            room = self._get_room_or_raise(code)
            player = self._get_player_or_raise(room, player_id)
            old_team_id = player.team_id
            kicked_sids = runtime.get_player_sids(player.id)

            # Убираем голос игрока в фазе выбора стартового региона
            if old_team_id is not None and old_team_id in runtime.selection_votes:
                runtime.selection_votes[old_team_id].pop(player.id, None)
                if not runtime.selection_votes[old_team_id]:
                    runtime.selection_votes.pop(old_team_id, None)

            # Освобождаем активный вопрос и все слоты игрока в регионах/дуэлях
            affected_regions: set[str] = set()
            att = runtime.active_attempts.get(player.id)
            if att is not None:
                if att.mode == "region":
                    affected_regions.add(att.region_id)
                else:
                    att.cancel_timer()
                    runtime.active_attempts.pop(player.id, None)

            for rid, battle in list(runtime.region_battles.items()):
                if any(player.id in pids for pids in battle.slots.values()):
                    affected_regions.add(rid)

            for rid in sorted(affected_regions):
                upd = self._release_player_region_slot_unlocked(room, runtime, player.id, rid)
                if upd is not None:
                    region_updates.append(upd)

            runtime.player_cooldowns.pop(player.id, None)
            runtime.player_sids.pop(player.id, None)

            db.session.delete(player)
            db.session.commit()
            snapshot = self._build_snapshot_unlocked(room, runtime)

        kick_message = "Ведущий удалил вас из комнаты. Вы можете зарегистрироваться заново."
        kick_payload = {
            "player_id": player_id,
            "room_code": code,
            "message": kick_message,
        }
        room_ch = self.room_channel(code)
        team_ch = self.team_channel(code, old_team_id) if old_team_id is not None else None

        for sid in kicked_sids:
            self._emit("player_kicked", kick_payload, to=sid)
            self.registry.pop_session(sid)
            server = getattr(socketio, "server", None)
            if server is not None:
                try:
                    server.leave_room(sid, room_ch)
                    if team_ch is not None:
                        server.leave_room(sid, team_ch)
                except Exception:
                    pass

        for upd in region_updates:
            self._emit_to_room(code, "region:updated", upd)
        self._emit_to_room(code, "room:state", snapshot)

        return {
            "kicked": True,
            "player_id": player_id,
            "room": snapshot,
        }

    def join_room_player(self, room_code: str, first_name: str, last_name: str) -> tuple[dict, dict]:
        code = (room_code or "").strip().upper()
        if not isinstance(first_name, str) or not isinstance(last_name, str):
            raise GameError("VALIDATION_ERROR", "Укажите имя и фамилию", 400)
        fn = " ".join(first_name.strip().split())
        ln = " ".join(last_name.strip().split())
        if not fn or not ln:
            raise GameError("VALIDATION_ERROR", "Имя и фамилия не могут быть пустыми", 400)
        if len(fn) > 64 or len(ln) > 64:
            raise GameError("VALIDATION_ERROR", "Имя и фамилия не должны превышать 64 символа", 400)

        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "lobby":
                raise GameError(
                    "INVALID_PHASE",
                    "Регистрация новых игроков доступна только в фазе лобби",
                    409,
                )

            player = Player(
                room_id=room.id,
                team_id=None,
                first_name=fn,
                last_name=ln,
                created_at=self.now(),
            )
            db.session.add(player)
            db.session.commit()

            player_dict = {
                **player.to_public_dict(),
                "session_token": player.session_token,
            }
            snapshot = self._build_snapshot_unlocked(room, runtime)

        self._emit_to_room(code, "room:state", snapshot)
        return player_dict, snapshot

    def get_player_me(self, room_code: str, session_token: str | None) -> dict:
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            player = self._get_player_by_token_or_raise(room, session_token)
            snapshot = self._build_snapshot_unlocked(room, runtime)
            active_q = self._get_active_question_payload_unlocked(room, runtime, player)
            now = self.now()
            cd_until = runtime.get_active_cooldown(player.id, now)
            cd_secs, cd_iso = self._cooldown_fields(cd_until, now)
            return {
                "player": player.to_public_dict(),
                "room": snapshot,
                "active_question": active_q,
                "cooldown_seconds": cd_secs,
                "cooldown_until": cd_iso,
            }

    def _get_active_question_payload_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        player: Player,
    ) -> dict | None:
        attempt = runtime.active_attempts.get(player.id)
        if attempt is None:
            return None
        now = self.now()
        if now > attempt.expires_at:
            return None
        own_score: int | None = None
        if attempt.mode == "kaliningrad" and player.team_id is not None:
            team = db.session.get(Team, player.team_id)
            own_score = team.kaliningrad_score if team is not None else 0
        cd_until = runtime.get_active_cooldown(player.id, now)
        return attempt.to_payload(now, own_team_score=own_score, cooldown_until=cd_until)

    # ------------------------------------------------------------------
    # Socket.IO подключение / отключение / выбор команды (Лобби)
    # ------------------------------------------------------------------

    def authenticate_socket_join(
        self,
        *,
        sid: str,
        room_code: str,
        role: str,
        player_token: str | None = None,
        admin_verified: bool = False,
    ) -> tuple[SocketSession, dict, dict | None, dict | None]:
        """Регистрирует сокет в комнате.

        Возвращает:
        (session, snapshot, active_question_payload, kaliningrad_team_score_payload)
        """
        code = (room_code or "").strip().upper()
        if role not in ("player", "projector", "admin"):
            raise GameError("VALIDATION_ERROR", "Некорректная роль подключения", 400)

        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            player_id: int | None = None
            team_id: int | None = None
            active_q: dict | None = None
            kgd_score_payload: dict | None = None

            if role == "admin":
                if not admin_verified:
                    raise GameError("UNAUTHORIZED", "Недействительный токен администратора", 401)
            elif role == "player":
                player = self._get_player_by_token_or_raise(room, player_token)
                player_id = player.id
                team_id = player.team_id
                runtime.register_player_sid(player.id, sid)
                active_q = self._get_active_question_payload_unlocked(room, runtime, player)
                if room.kaliningrad_status == "active" and player.team_id is not None:
                    team = db.session.get(Team, player.team_id)
                    if team is not None and not team.is_eliminated:
                        kgd_score_payload = {
                            "team_id": team.id,
                            "score": team.kaliningrad_score,
                        }

            session = SocketSession(
                sid=sid,
                room_code=room.code,
                role=role,
                player_id=player_id,
                team_id=team_id,
            )
            prev = self.registry.set_session(session)
            if prev is not None and prev.player_id is not None and (
                prev.room_code != room.code or prev.player_id != player_id
            ):
                prev_rt = self.registry.get_room(prev.room_code)
                with prev_rt.lock:
                    prev_rt.unregister_player_sid(prev.player_id, sid)

            snapshot = self._build_snapshot_unlocked(room, runtime)
            return session, snapshot, active_q, kgd_score_payload

    def handle_socket_disconnect(self, sid: str) -> SocketSession | None:
        session = self.registry.pop_session(sid)
        if session is None or session.role != "player" or session.player_id is None:
            return session

        runtime = self.registry.get_room(session.room_code)
        region_update_payload: dict | None = None

        with runtime.lock:
            went_offline = runtime.unregister_player_sid(session.player_id, sid)
            if went_offline:
                attempt = runtime.active_attempts.get(session.player_id)
                if attempt is not None:
                    if attempt.mode == "region":
                        room = db.session.query(Room).filter_by(code=session.room_code).first()
                        if room is not None:
                            region_update_payload = self._release_player_region_slot_unlocked(
                                room, runtime, session.player_id, attempt.region_id
                            )
                    else:
                        attempt.cancel_timer()
                        runtime.active_attempts.pop(session.player_id, None)

        if region_update_payload is not None:
            self._emit_to_room(session.room_code, "region:updated", region_update_payload)

        return session

    def select_team(
        self,
        room_code: str,
        player_id: int,
        team_id: int | None,
    ) -> tuple[int | None, int | None, dict]:
        """Выбор, смена или выход из команды (team_id=None) в фазе lobby.

        Возвращает (old_team_id, new_team_id, room_snapshot).
        """
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "lobby":
                raise GameError(
                    "INVALID_PHASE",
                    "Смена команды возможна только в лобби",
                    409,
                )
            player = self._get_player_or_raise(room, player_id)
            old_team_id = player.team_id

            if team_id is None:
                player.team_id = None
                db.session.commit()
                snapshot = self._build_snapshot_unlocked(room, runtime)
            else:
                if not isinstance(team_id, int) or isinstance(team_id, bool):
                    raise GameError("VALIDATION_ERROR", "Некорректный идентификатор команды", 400)
                target_team = (
                    db.session.query(Team)
                    .filter_by(id=team_id, room_id=room.id)
                    .first()
                )
                if target_team is None:
                    raise GameError("NOT_FOUND", "Команда не найдена", 404)

                if old_team_id != target_team.id:
                    current_count = (
                        db.session.query(Player.id)
                        .filter_by(room_id=room.id, team_id=target_team.id)
                        .count()
                    )
                    if current_count >= room.max_players_per_team:
                        raise GameError(
                            "TEAM_FULL",
                            "В этой команде уже нет свободных мест",
                            409,
                        )
                    player.team_id = target_team.id
                    db.session.commit()

                snapshot = self._build_snapshot_unlocked(room, runtime)

            new_team_id = player.team_id

        self._emit_to_room(code, "room:state", snapshot)
        return old_team_id, new_team_id, snapshot

    # ------------------------------------------------------------------
    # Фаза А: выбор стартовых субъектов
    # ------------------------------------------------------------------

    def start_selection(self, room_code: str) -> dict:
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "lobby":
                raise GameError(
                    "INVALID_PHASE",
                    "Выбор стартовых регионов можно запустить только из лобби",
                    409,
                )

            teams = (
                db.session.query(Team)
                .filter_by(room_id=room.id)
                .order_by(Team.slot_index.asc())
                .all()
            )
            player_counts = dict(
                db.session.query(Player.team_id, func.count(Player.id))
                .filter(Player.room_id == room.id, Player.team_id.isnot(None))
                .group_by(Player.team_id)
                .all()
            )

            active_teams = [t for t in teams if player_counts.get(t.id, 0) > 0]
            if not active_teams:
                raise GameError(
                    "VALIDATION_ERROR",
                    "Нельзя начать игру: ни в одной команде нет игроков",
                    400,
                )

            for team in teams:
                if player_counts.get(team.id, 0) == 0:
                    team.is_eliminated = True
                else:
                    team.is_eliminated = False

            now = self.now()
            discussion_secs = self.selection_discussion_seconds
            room.status = "starting_selection"
            room.selection_discussion_ends_at = now + timedelta(seconds=discussion_secs)
            runtime.selection_votes.clear()
            db.session.commit()

            if discussion_secs > 0:
                handle = self._schedule_timer(
                    discussion_secs,
                    lambda c=code: self.handle_selection_discussion_end(c),
                )
                runtime.set_selection_timer(handle)

            snapshot = self._build_snapshot_unlocked(room, runtime)

        self._emit_to_room(code, "room:state", snapshot)
        return snapshot

    def handle_selection_discussion_end(self, room_code: str) -> dict | None:
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = db.session.query(Room).filter_by(code=code).first()
            if room is None or room.status != "starting_selection":
                return None
            runtime.selection_timer = None
            payload = {
                "voting_open": True,
                "server_time": format_iso_utc(self.now()),
            }
        self._emit_to_room(code, "selection:voting_opened", payload)
        return payload

    def vote_starting_region(
        self,
        room_code: str,
        player_id: int,
        region_id: str,
    ) -> dict:
        code = (room_code or "").strip().upper()
        if not isinstance(region_id, str) or not region_id.strip():
            raise GameError("VALIDATION_ERROR", "Укажите идентификатор субъекта РФ", 400)
        rid = region_id.strip()

        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "starting_selection":
                raise GameError(
                    "INVALID_PHASE",
                    "Голосование доступно только на этапе выбора стартового региона",
                    409,
                )

            player = self._get_player_or_raise(room, player_id)
            if player.team_id is None:
                raise GameError("FORBIDDEN", "Вы не состоите ни в одной команде", 403)

            team = db.session.get(Team, player.team_id)
            if team is None or team.is_eliminated:
                raise GameError("FORBIDDEN", "Ваша команда не участвует в игре", 403)

            if not self._is_voting_open(room, self.now()):
                raise GameError(
                    "VOTING_LOCKED",
                    "Идёт обсуждение — голосование откроется после завершения 20-секундного таймера",
                    409,
                )

            if team.start_region_locked:
                raise GameError(
                    "TEAM_ALREADY_LOCKED",
                    "Стартовый регион вашей команды уже зафиксирован",
                    409,
                )

            if rid not in self.graph:
                raise GameError("NOT_FOUND", f"Субъект РФ {rid} не найден", 404)

            if rid == KALININGRAD_ID:
                raise GameError(
                    "REGION_FORBIDDEN",
                    "Калининградскую область нельзя выбрать в качестве стартового региона",
                    409,
                )

            locked_ids = self._locked_start_region_ids(room)
            if not self.graph.is_valid_start_region(
                rid, locked_ids, min_distance=MIN_START_BFS_DISTANCE
            ):
                raise GameError(
                    "DISTANCE_TOO_CLOSE",
                    "Субъект расположен слишком близко к уже занятому стартовому региону (требуется BFS >= 2)",
                    409,
                )

            team_votes = runtime.selection_votes.setdefault(team.id, {})
            team_votes[player.id] = rid

            team_players_count = (
                db.session.query(Player.id)
                .filter_by(room_id=room.id, team_id=team.id)
                .count()
            )
            votes_for_rid = sum(1 for v in team_votes.values() if v == rid)

            locked_event: dict | None = None
            event_dict: dict | None = None

            if team_players_count > 0 and votes_for_rid == team_players_count:
                cleared_team_ids, ev = self._lock_team_start_region_unlocked(
                    room, runtime, team, rid
                )
                locked_event = {
                    "team_id": team.id,
                    "region_id": rid,
                    "cleared_team_ids": cleared_team_ids,
                }
                event_dict = self._serialize_event(ev)
                db.session.commit()

            region_rows = db.session.query(RoomRegion).filter_by(room_id=room.id).all()
            updated_locked = self._locked_start_region_ids(room)
            payload = {
                "votes_by_team": self._serialize_votes_by_team(runtime),
                "blocked_region_ids": sorted(
                    self.graph.blocked_start_regions(
                        updated_locked, min_distance=MIN_START_BFS_DISTANCE
                    )
                ),
                "locked_event": locked_event,
                "regions": {
                    rr.region_id: self._serialize_region(rr, room.scale_length, runtime)
                    for rr in region_rows
                },
                "teams": self._serialize_teams(room, region_rows),
                "event": event_dict,
            }

        self._emit_to_room(code, "selection:updated", payload)
        return payload

    def _lock_team_start_region_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        team: Team,
        region_id: str,
    ) -> tuple[list[int], GameEvent]:
        team.start_region_id = region_id
        team.start_region_locked = True

        rr = (
            db.session.query(RoomRegion)
            .filter_by(room_id=room.id, region_id=region_id)
            .one()
        )
        rr.owner_team_id = team.id
        rr.scale_team_id = team.id
        rr.scale_value = room.scale_length

        runtime.selection_votes.pop(team.id, None)

        # Сброс чужих голосов в радиусе BFS <= 1 (т.е. < MIN_START_BFS_DISTANCE)
        newly_blocked = self.graph.regions_within_distance(
            region_id, MIN_START_BFS_DISTANCE - 1
        )
        cleared_teams: set[int] = set()
        for other_team_id in list(runtime.selection_votes.keys()):
            other_votes = runtime.selection_votes[other_team_id]
            for pid in list(other_votes.keys()):
                if other_votes[pid] in newly_blocked:
                    del other_votes[pid]
                    cleared_teams.add(other_team_id)
            if not other_votes:
                runtime.selection_votes.pop(other_team_id, None)

        region_name = self.graph.get(region_id).name
        ev = self._add_event(
            room,
            "start_locked",
            f"Команда «{team.name}» выбрала стартовый регион: {region_name}",
            {"team_id": team.id, "region_id": region_id},
        )
        return sorted(cleared_teams), ev

    def start_game(self, room_code: str) -> dict:
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "starting_selection":
                raise GameError(
                    "INVALID_PHASE",
                    "Запустить основную игру можно только из фазы выбора стартовых регионов",
                    409,
                )

            runtime.set_selection_timer(None)

            teams = (
                db.session.query(Team)
                .filter_by(room_id=room.id, is_eliminated=False, start_region_locked=False)
                .order_by(Team.slot_index.asc())
                .all()
            )

            for team in teams:
                locked_ids = self._locked_start_region_ids(room)
                team_votes = runtime.selection_votes.get(team.id, {})
                valid_votes = [
                    rid
                    for rid in team_votes.values()
                    if self.graph.is_valid_start_region(
                        rid, locked_ids, min_distance=MIN_START_BFS_DISTANCE
                    )
                ]
                if valid_votes:
                    tally = Counter(valid_votes)
                    max_votes = max(tally.values())
                    leaders = sorted(rid for rid, cnt in tally.items() if cnt == max_votes)
                    chosen_id = self.rng.choice(leaders)
                else:
                    candidates = self.graph.valid_start_regions(
                        locked_ids, min_distance=MIN_START_BFS_DISTANCE
                    )
                    if candidates:
                        chosen_id = self.rng.choice(candidates)
                    else:
                        # Защитный fallback при экстремальном числе команд:
                        # берём свободный не-Калининградский регион с максимальной дистанцией
                        taken = set(locked_ids) | {KALININGRAD_ID}
                        fallback = [rid for rid in self.graph.region_ids if rid not in taken]
                        if not fallback:
                            raise GameError(
                                "REGION_FORBIDDEN",
                                "Недостаточно свободных субъектов для старта всех команд",
                                409,
                            )
                        chosen_id = max(
                            fallback,
                            key=lambda rid: min(
                                (self.graph.distance(rid, lid) or 0) for lid in locked_ids
                            )
                            if locked_ids
                            else 0,
                        )

                self._lock_team_start_region_unlocked(room, runtime, team, chosen_id)

            runtime.selection_votes.clear()

            now = self.now()
            room.status = "playing"
            room.game_started_at = now
            room.game_ends_at = now + timedelta(seconds=room.duration_seconds)
            db.session.commit()

            handle = self._schedule_timer(
                room.duration_seconds,
                lambda c=code: self.finish_game(c, reason="timer"),
            )
            runtime.set_game_timer(handle)

            snapshot = self._build_snapshot_unlocked(room, runtime)

        self._emit_to_room(code, "room:state", snapshot)
        return snapshot

    # ------------------------------------------------------------------
    # Подбор неповторяющегося вопроса (с мягким сбросом для пары team_id, region_id)
    # ------------------------------------------------------------------

    def _pick_question_for_team_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        team_id: int,
        region_id: str,
    ) -> Question:
        pool = (
            db.session.query(Question)
            .filter_by(region_id=region_id)
            .order_by(Question.id.asc())
            .all()
        )
        if not pool:
            raise GameError(
                "NOT_FOUND",
                f"В базе данных отсутствуют вопросы для региона {region_id}",
                404,
            )

        pool_ids = [q.id for q in pool]
        used_rows = (
            db.session.query(TeamUsedQuestion.question_id)
            .filter(
                TeamUsedQuestion.room_id == room.id,
                TeamUsedQuestion.team_id == team_id,
                TeamUsedQuestion.question_id.in_(pool_ids),
            )
            .all()
        )
        used_ids = {row[0] for row in used_rows}

        # Исключаем вопросы, которые прямо сейчас открыты у сокомандников в этом же регионе
        inflight_ids = {
            att.question_id
            for att in runtime.active_attempts.values()
            if att.team_id == team_id and att.region_id == region_id
        }

        unused = [q for q in pool if q.id not in used_ids and q.id not in inflight_ids]
        if not unused:
            # Мягкий сброс истории ТОЛЬКО для пары (team_id, region_id)
            db.session.query(TeamUsedQuestion).filter(
                TeamUsedQuestion.room_id == room.id,
                TeamUsedQuestion.team_id == team_id,
                TeamUsedQuestion.question_id.in_(pool_ids),
            ).delete(synchronize_session=False)
            db.session.flush()

            # После сброса повторно исключаем активные вопросы сокомандников, если есть выбор
            unused = [q for q in pool if q.id not in inflight_ids] or list(pool)

        chosen = self.rng.choice(unused)
        db.session.add(
            TeamUsedQuestion(
                room_id=room.id,
                team_id=team_id,
                question_id=chosen.id,
            )
        )
        db.session.flush()
        return chosen

    def _issue_region_attempt_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        player_id: int,
        team_id: int,
        region_id: str,
    ) -> ActiveAttempt:
        question = self._pick_question_for_team_unlocked(room, runtime, team_id, region_id)
        now = self.now()
        timeout_secs = self.question_timeout_seconds
        cd_until = runtime.get_active_cooldown(player_id, now)
        # Откладываем старт 30-секундного таймера до окончания кулдауна, чтобы игрок не терял время на чтение
        available_at = cd_until if cd_until is not None else now
        expires_at = available_at + timedelta(seconds=timeout_secs)
        timer_delay = max(0.0, (expires_at - now).total_seconds())
        attempt_id = str(uuid.uuid4())
        region_info = self.graph.get(region_id)

        attempt = ActiveAttempt(
            attempt_id=attempt_id,
            mode="region",
            region_id=region_id,
            region_name=region_info.name,
            player_id=player_id,
            team_id=team_id,
            question_id=question.id,
            question_public=question.to_public_dict(),
            correct_index=question.correct_index,
            expires_at=expires_at,
            duration_seconds=timeout_secs,
            cooldown_until=cd_until,
        )
        prev = runtime.active_attempts.get(player_id)
        if prev is not None:
            prev.cancel_timer()
        runtime.active_attempts[player_id] = attempt

        attempt.timer = self._schedule_timer(
            timer_delay,
            lambda c=room.code, aid=attempt_id: self.handle_question_timeout(c, aid),
        )
        return attempt

    # ------------------------------------------------------------------
    # Фаза Б: вход, выход, ответы и таймауты по обычным регионам
    # ------------------------------------------------------------------

    def enter_region(
        self,
        room_code: str,
        player_id: int,
        region_id: str,
        *,
        preferred_sid: str | None = None,
    ) -> tuple[dict, dict]:
        """Вход игрока в атаку или защиту субъекта РФ.

        Возвращает (question_assigned_payload, region_updated_payload).
        """
        code = (room_code or "").strip().upper()
        if not isinstance(region_id, str) or not region_id.strip():
            raise GameError("VALIDATION_ERROR", "Укажите идентификатор субъекта РФ", 400)
        rid = region_id.strip()

        runtime = self.registry.get_room(code)
        old_region_update: dict | None = None

        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "playing":
                raise GameError(
                    "INVALID_PHASE",
                    "Атака и защита регионов доступны только во время основной игры",
                    409,
                )
            if room.kaliningrad_status == "active":
                raise GameError(
                    "INVALID_PHASE",
                    "Во время блица «Калининград» обычные атаки по карте приостановлены",
                    409,
                )

            player = self._get_player_or_raise(room, player_id)
            if player.team_id is None:
                raise GameError("FORBIDDEN", "Игрок не состоит в команде", 403)
            team = db.session.get(Team, player.team_id)
            if team is None or team.is_eliminated:
                raise GameError("FORBIDDEN", "Ваша команда выбыла из игры", 403)

            if rid not in self.graph:
                raise GameError("NOT_FOUND", f"Субъект РФ {rid} не найден", 404)
            if rid == KALININGRAD_ID:
                raise GameError(
                    "REGION_FORBIDDEN",
                    "Калининградская область разыгрывается только в специальном блице",
                    409,
                )

            rr = (
                db.session.query(RoomRegion)
                .filter_by(room_id=room.id, region_id=rid)
                .one()
            )
            if rr.is_locked:
                raise GameError(
                    "REGION_FORBIDDEN",
                    "Этот субъект РФ заблокирован",
                    409,
                )

            # Если игрок уже отвечает в ЭТОМ же регионе с неистёкшим вопросом — идемпотентно возвращаем его
            existing = runtime.active_attempts.get(player.id)
            now = self.now()
            if (
                existing is not None
                and existing.mode == "region"
                and existing.region_id == rid
                and now <= existing.expires_at
            ):
                cd_until = runtime.get_active_cooldown(player.id, now)
                q_payload = existing.to_payload(now, cooldown_until=cd_until)
                region_payload = self._build_region_updated_payload_unlocked(
                    room, runtime, rr, captured=False, captured_by=None, eliminated_id=None, event=None
                )
                self._emit_to_player(
                    runtime, player.id, "question:assigned", q_payload, preferred_sid=preferred_sid
                )
                return q_payload, region_payload

            battle = runtime.get_battle(rid)

            # Проверяем доступность региона для атаки/защиты
            if rr.owner_team_id == team.id:
                current_state = ScaleState(rr.owner_team_id, rr.scale_team_id, rr.scale_value)
                attacker = battle.attacker_team_id(rr.owner_team_id)
                if attacker is None and not is_scale_damaged(current_state, room.scale_length):
                    raise GameError(
                        "REGION_FORBIDDEN",
                        "Этот субъект уже полностью контролируется вашей командой и не подвергается атаке",
                        409,
                    )
            else:
                owned_ids = [
                    row[0]
                    for row in db.session.query(RoomRegion.region_id)
                    .filter_by(room_id=room.id, owner_team_id=team.id)
                    .all()
                ]
                attackable = self.graph.attackable_regions(owned_ids)
                if rid not in attackable:
                    raise GameError(
                        "REGION_FORBIDDEN",
                        "Можно атаковать только субъекты, граничащие с вашей территорией",
                        409,
                    )

            # Проверяем лимит 2 команд на регион (на занятом регионе слот №1 за владельцем)
            if rr.owner_team_id is not None:
                if team.id != rr.owner_team_id:
                    current_attacker = battle.attacker_team_id(rr.owner_team_id)
                    if current_attacker is not None and current_attacker != team.id:
                        raise GameError(
                            "DUEL_TEAMS_FULL",
                            "За этот субъект уже сражаются 2 команды",
                            409,
                        )
            else:
                active_teams = battle.active_teams()
                if team.id not in active_teams and len(active_teams) >= MAX_TEAMS_PER_REGION:
                    raise GameError(
                        "DUEL_TEAMS_FULL",
                        "За этот субъект уже сражаются 2 команды",
                        409,
                    )

            # Проверяем лимит 2 игроков от команды в регионе
            already_in_slot = battle.has_player(team.id, player.id)
            if not already_in_slot and battle.player_count(team.id) >= MAX_PLAYERS_PER_TEAM_IN_REGION:
                raise GameError(
                    "TEAM_SLOTS_FULL",
                    "От вашей команды уже отвечают 2 игрока по этому региону",
                    409,
                )

            # Если игрок был в другом регионе — освобождаем старый слот без изменения шкалы.
            # Из своего региона выходим без штрафа; при побеге из нейтрального/чужого — кулдаун.
            if existing is not None and existing.mode == "region" and existing.region_id != rid:
                old_rr = (
                    db.session.query(RoomRegion)
                    .filter_by(room_id=room.id, region_id=existing.region_id)
                    .first()
                )
                leaving_own = old_rr is not None and old_rr.owner_team_id == team.id
                if (
                    not leaving_own
                    and runtime.get_active_cooldown(player.id, now) is None
                    and self.wrong_answer_cooldown_seconds > 0
                ):
                    runtime.set_cooldown(
                        player.id,
                        now + timedelta(seconds=self.wrong_answer_cooldown_seconds),
                    )
                old_region_update = self._release_player_region_slot_unlocked(
                    room, runtime, player.id, existing.region_id
                )

            attempt = self._issue_region_attempt_unlocked(
                room, runtime, player.id, team.id, rid
            )
            battle.add_player(team.id, player.id)
            db.session.commit()

            now = self.now()
            cd_until = runtime.get_active_cooldown(player.id, now)
            q_payload = attempt.to_payload(now, cooldown_until=cd_until)
            region_payload = self._build_region_updated_payload_unlocked(
                room, runtime, rr, captured=False, captured_by=None, eliminated_id=None, event=None
            )

        if old_region_update is not None:
            self._emit_to_room(code, "region:updated", old_region_update)
        self._emit_to_player(
            runtime, player_id, "question:assigned", q_payload, preferred_sid=preferred_sid
        )
        self._emit_to_room(code, "region:updated", region_payload)
        return q_payload, region_payload

    def leave_region(
        self,
        room_code: str,
        player_id: int,
        region_id: str | None = None,
        *,
        preferred_sid: str | None = None,
    ) -> dict | None:
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        left_payload: dict | None = None
        with runtime.lock:
            room = self._get_room_or_raise(code)
            target_rid = region_id.strip() if isinstance(region_id, str) and region_id.strip() else None
            att = runtime.active_attempts.get(player_id)
            if target_rid is None:
                if att is not None and att.mode == "region":
                    target_rid = att.region_id
            if target_rid is None:
                return None

            now = self.now()
            # Штраф за добровольный выход из активного вопроса: 20-секундный кулдаун,
            # при этом прогресс шкалы контроля НЕ меняется.
            # Выход из СВОЕГО региона (owner_team_id == team_id) выполняется без штрафа и без кулдауна.
            had_active_attempt = (
                att is not None
                and att.mode == "region"
                and att.region_id == target_rid
                and room.status == "playing"
                and room.kaliningrad_status != "active"
            )
            rr_leaving = (
                db.session.query(RoomRegion)
                .filter_by(room_id=room.id, region_id=target_rid)
                .first()
            )
            is_own_region = (
                rr_leaving is not None
                and att is not None
                and rr_leaving.owner_team_id is not None
                and rr_leaving.owner_team_id == att.team_id
            )
            cd_until = runtime.get_active_cooldown(player_id, now)
            if (
                had_active_attempt
                and not is_own_region
                and cd_until is None
                and self.wrong_answer_cooldown_seconds > 0
            ):
                cd_until = runtime.set_cooldown(
                    player_id,
                    now + timedelta(seconds=self.wrong_answer_cooldown_seconds),
                )

            payload = self._release_player_region_slot_unlocked(
                room, runtime, player_id, target_rid
            )

            if payload is not None:
                cd_secs, cd_iso = self._cooldown_fields(cd_until, now)
                left_payload = {
                    "region_id": target_rid,
                    "cooldown_seconds": cd_secs,
                    "cooldown_until": cd_iso,
                    "server_time": format_iso_utc(now),
                }

        if left_payload is not None:
            self._emit_to_player(
                runtime, player_id, "region:left", left_payload, preferred_sid=preferred_sid
            )
        if payload is not None:
            self._emit_to_room(code, "region:updated", payload)
        return payload

    def _release_player_region_slot_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        player_id: int,
        region_id: str,
    ) -> dict | None:
        changed = False
        attempt = runtime.active_attempts.get(player_id)
        if attempt is not None and attempt.mode == "region" and attempt.region_id == region_id:
            attempt.cancel_timer()
            runtime.active_attempts.pop(player_id, None)
            changed = True

        battle = runtime.region_battles.get(region_id)
        if battle is not None:
            for tid in list(battle.slots.keys()):
                if battle.remove_player(tid, player_id):
                    changed = True

        if not changed:
            return None

        rr = (
            db.session.query(RoomRegion)
            .filter_by(room_id=room.id, region_id=region_id)
            .first()
        )
        if rr is None:
            return None

        return self._build_region_updated_payload_unlocked(
            room, runtime, rr, captured=False, captured_by=None, eliminated_id=None, event=None
        )

    def _build_region_updated_payload_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        rr: RoomRegion,
        *,
        captured: bool,
        captured_by: int | None,
        eliminated_id: int | None,
        event: GameEvent | None,
    ) -> dict:
        return {
            "region_id": rr.region_id,
            "region": self._serialize_region(rr, room.scale_length, runtime),
            "captured": captured,
            "captured_by_team_id": captured_by,
            "eliminated_team_id": eliminated_id,
            "event": self._serialize_event(event) if event is not None else None,
            "teams": self._serialize_teams(room),
        }

    def answer_question(
        self,
        room_code: str,
        player_id: int,
        attempt_id: str,
        option_index: int,
        *,
        preferred_sid: str | None = None,
    ) -> tuple[dict, dict]:
        """Обработка ответа игрока на вопрос по обычному субъекту РФ."""
        if not isinstance(attempt_id, str) or not attempt_id.strip():
            raise GameError("VALIDATION_ERROR", "Некорректный attempt_id", 400)
        if not isinstance(option_index, int) or isinstance(option_index, bool) or not (0 <= option_index <= 3):
            raise GameError("VALIDATION_ERROR", "option_index должен быть от 0 до 3", 400)

        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)

        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "playing" or room.kaliningrad_status == "active":
                raise GameError("QUESTION_EXPIRED", "Вопрос более неактуален", 409)

            now = self.now()
            attempt = runtime.active_attempts.get(player_id)
            if (
                attempt is None
                or attempt.mode != "region"
                or attempt.attempt_id != attempt_id
                or now > attempt.expires_at
            ):
                raise GameError("QUESTION_EXPIRED", "Время на ответ истекло или вопрос уже закрыт", 409)

            cd_until = runtime.get_active_cooldown(player_id, now)
            if cd_until is not None:
                rem = max(1, int(math.ceil((cd_until - now).total_seconds())))
                raise GameError(
                    "ANSWER_COOLDOWN",
                    f"Подождите {rem} сек. перед следующим ответом",
                    409,
                )

            is_correct = option_index == attempt.correct_index
            return self._resolve_region_attempt_locked(
                room=room,
                runtime=runtime,
                attempt=attempt,
                is_correct=is_correct,
                reason="answered",
                preferred_sid=preferred_sid,
            )

    def handle_question_timeout(self, room_code: str, attempt_id: str) -> dict | None:
        """Срабатывание 30-секундного таймера вопроса (обычного или блица «Калининград»)."""
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        with runtime.lock:
            room = db.session.query(Room).filter_by(code=code).first()
            if room is None or room.status != "playing":
                return None

            attempt: ActiveAttempt | None = None
            for att in runtime.active_attempts.values():
                if att.attempt_id == attempt_id:
                    attempt = att
                    break
            if attempt is None:
                return None

            if attempt.mode == "kaliningrad":
                return self._resolve_kaliningrad_timeout_locked(room, runtime, attempt)

            if room.kaliningrad_status == "active":
                return None

            result_payload, _ = self._resolve_region_attempt_locked(
                room=room,
                runtime=runtime,
                attempt=attempt,
                is_correct=False,
                reason="timeout",
                preferred_sid=None,
            )
            return result_payload

    def _resolve_region_attempt_locked(
        self,
        *,
        room: Room,
        runtime: RoomRuntime,
        attempt: ActiveAttempt,
        is_correct: bool,
        reason: str,
        preferred_sid: str | None,
    ) -> tuple[dict, dict]:
        """Внутренняя обработка ответа/таймаута по региону (вызывается строго под runtime.lock)."""
        now = self.now()
        attempt.cancel_timer()
        runtime.active_attempts.pop(attempt.player_id, None)

        player = self._get_player_or_raise(room, attempt.player_id)
        player.total_answers += 1
        cooldown_until: datetime | None = None
        if is_correct:
            player.correct_answers += 1
        elif self.wrong_answer_cooldown_seconds > 0:
            cooldown_until = runtime.set_cooldown(
                attempt.player_id,
                now + timedelta(seconds=self.wrong_answer_cooldown_seconds),
            )

        rr = (
            db.session.query(RoomRegion)
            .filter_by(room_id=room.id, region_id=attempt.region_id)
            .one()
        )
        battle = runtime.get_battle(attempt.region_id)

        opponent_team_id = battle.opponent_for(attempt.team_id, rr.owner_team_id)
        prev_state = ScaleState(rr.owner_team_id, rr.scale_team_id, rr.scale_value)
        transition = apply_scale_step(
            state=prev_state,
            scale_length=room.scale_length,
            acting_team_id=attempt.team_id,
            is_correct=is_correct,
            opponent_team_id=opponent_team_id,
        )

        rr.owner_team_id = transition.current.owner_team_id
        rr.scale_team_id = transition.current.scale_team_id
        rr.scale_value = transition.current.scale_value

        battle_ended = False
        battle_end_reason: str | None = None
        next_question_payload: dict | None = None
        eliminated_team_id: int | None = None
        event_obj: GameEvent | None = None

        other_notifications: list[tuple[int, dict]] = []
        access_lost_notifications: list[tuple[int, dict]] = []
        extra_region_updates: list[dict] = []

        if transition.captured and transition.captured_by_team_id is not None:
            battle_ended = True
            winner_id = transition.captured_by_team_id
            battle_end_reason = "captured" if attempt.team_id == winner_id else "lost"

            winner_team = db.session.get(Team, winner_id)
            region_name = self.graph.get(rr.region_id).name
            winner_name = winner_team.name if winner_team is not None else str(winner_id)
            event_obj = self._add_event(
                room,
                "region_captured",
                f"Команда «{winner_name}» захватила {region_name}!",
                {"region_id": rr.region_id, "team_id": winner_id},
            )

            # Уведомляем и снимаем всех остальных участников боя в этом регионе
            participants = battle.all_players()
            battle.clear()
            for other_tid, other_pid in participants:
                if other_pid == attempt.player_id:
                    continue
                other_att = runtime.active_attempts.pop(other_pid, None)
                if other_att is not None:
                    other_att.cancel_timer()
                other_notifications.append(
                    (
                        other_pid,
                        {
                            "attempt_id": other_att.attempt_id if other_att else attempt.attempt_id,
                            "reason": reason,
                            "is_correct": other_tid == winner_id,
                            "region_id": rr.region_id,
                            "scale_cells": build_scale_cells(
                                rr.scale_team_id, rr.scale_value, room.scale_length
                            ),
                            "owner_team_id": rr.owner_team_id,
                            "battle_ended": True,
                            "battle_end_reason": "captured" if other_tid == winner_id else "lost",
                            "cooldown_seconds": 0,
                            "cooldown_until": None,
                            "server_time": format_iso_utc(now),
                            "next_question": None,
                        },
                    )
                )

            # Проверяем выбывание прежнего владельца (0 регионов)
            if transition.previous_owner_team_id is not None:
                remaining_count = (
                    db.session.query(RoomRegion.id)
                    .filter_by(room_id=room.id, owner_team_id=transition.previous_owner_team_id)
                    .count()
                )
                if remaining_count == 0:
                    prev_team = db.session.get(Team, transition.previous_owner_team_id)
                    if prev_team is not None and not prev_team.is_eliminated:
                        prev_team.is_eliminated = True
                        eliminated_team_id = prev_team.id
                        self._add_event(
                            room,
                            "team_eliminated",
                            f"Команда «{prev_team.name}» потеряла все регионы и выбыла из игры!",
                            {"team_id": prev_team.id},
                        )
                        # Освобождаем все слоты выбывшей команды и сбрасываем её прогресс захвата
                        elim_notifs, elim_updates = self._clear_eliminated_team_slots_unlocked(
                            room, runtime, prev_team.id
                        )
                        other_notifications.extend(elim_notifs)
                        extra_region_updates.extend(elim_updates)

            # Проверяем всех атакующих игроков: если после смены владельца у их команды
            # не осталось ни одного граничащего региона, выводим их на карту без штрафа
            border_notifs, border_updates = self._evict_borderless_attackers_unlocked(
                room, runtime, now
            )
            access_lost_notifications.extend(border_notifs)
            extra_region_updates.extend(border_updates)

        elif (
            transition.restored_full
            and battle.attacker_team_id(rr.owner_team_id) is None
        ) or (
            rr.owner_team_id == attempt.team_id
            and rr.scale_team_id == rr.owner_team_id
            and rr.scale_value == room.scale_length
            and battle.attacker_team_id(rr.owner_team_id) is None
        ):
            # Владелец полностью восстановил свою шкалу без активных атакующих
            battle_ended = True
            battle_end_reason = "captured"
            participants = battle.all_players()
            battle.clear()
            for _, other_pid in participants:
                if other_pid == attempt.player_id:
                    continue
                other_att = runtime.active_attempts.pop(other_pid, None)
                if other_att is not None:
                    other_att.cancel_timer()
                other_notifications.append(
                    (
                        other_pid,
                        {
                            "attempt_id": other_att.attempt_id if other_att else attempt.attempt_id,
                            "reason": reason,
                            "is_correct": True,
                            "region_id": rr.region_id,
                            "scale_cells": build_scale_cells(
                                rr.scale_team_id, rr.scale_value, room.scale_length
                            ),
                            "owner_team_id": rr.owner_team_id,
                            "battle_ended": True,
                            "battle_end_reason": "captured",
                            "cooldown_seconds": 0,
                            "cooldown_until": None,
                            "server_time": format_iso_utc(now),
                            "next_question": None,
                        },
                    )
                )
        else:
            # Если сработал таймаут у оффлайн-игрока — освобождаем слот автоматически!
            if reason == "timeout" and not runtime.is_player_online(attempt.player_id):
                battle.remove_player(attempt.team_id, attempt.player_id)
                battle_ended = True
                battle_end_reason = "disconnected"
                next_question_payload = None
            else:
                next_att = self._issue_region_attempt_unlocked(
                    room, runtime, attempt.player_id, attempt.team_id, attempt.region_id
                )
                next_question_payload = next_att.to_payload(
                    now, cooldown_until=runtime.get_active_cooldown(attempt.player_id, now)
                )

        db.session.commit()

        cd_secs, cd_iso = self._cooldown_fields(cooldown_until, now)
        result_payload = {
            "attempt_id": attempt.attempt_id,
            "reason": reason,
            "forfeited": reason == "left_page",
            "is_correct": is_correct,
            "region_id": rr.region_id,
            "scale_cells": build_scale_cells(
                rr.scale_team_id, rr.scale_value, room.scale_length
            ),
            "owner_team_id": rr.owner_team_id,
            "battle_ended": battle_ended,
            "battle_end_reason": battle_end_reason,
            "cooldown_seconds": cd_secs,
            "cooldown_until": cd_iso,
            "server_time": format_iso_utc(now),
            "next_question": next_question_payload,
        }
        region_payload = self._build_region_updated_payload_unlocked(
            room,
            runtime,
            rr,
            captured=transition.captured,
            captured_by=transition.captured_by_team_id,
            eliminated_id=eliminated_team_id,
            event=event_obj,
        )

        # Рассылка событий
        self._emit_to_player(
            runtime,
            attempt.player_id,
            "question:result",
            result_payload,
            preferred_sid=preferred_sid,
        )
        for other_pid, payload in other_notifications:
            self._emit_to_player(runtime, other_pid, "question:result", payload)
        for lost_pid, payload in access_lost_notifications:
            self._emit_to_player(runtime, lost_pid, "region_access_lost", payload)
        self._emit_to_room(room.code, "region:updated", region_payload)
        for upd in extra_region_updates:
            self._emit_to_room(room.code, "region:updated", upd)

        return result_payload, region_payload

    def _clear_eliminated_team_slots_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        eliminated_team_id: int,
    ) -> tuple[list[tuple[int, dict]], list[dict]]:
        notifications: list[tuple[int, dict]] = []
        region_updates: list[dict] = []
        affected_regions: set[str] = set()

        # Сбрасываем прогресс захвата выбывшей команды в 0 на всех регионах, где она
        # успела перевести шкалу в свой цвет (нейтральных и чужих).
        # Регионы, где шкала осталась в цвете защитников (scale_team_id != eliminated_team_id),
        # остаются без изменений.
        eliminated_scale_regions = (
            db.session.query(RoomRegion)
            .filter_by(room_id=room.id, scale_team_id=eliminated_team_id)
            .all()
        )
        for rr in eliminated_scale_regions:
            rr.scale_team_id = None
            rr.scale_value = 0
            affected_regions.add(rr.region_id)

        for rid, battle in list(runtime.region_battles.items()):
            pids = list(battle.slots.get(eliminated_team_id, ()))
            if not pids:
                continue
            affected_regions.add(rid)
            rr = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id=rid).first()
            scale_cells = (
                build_scale_cells(rr.scale_team_id, rr.scale_value, room.scale_length)
                if rr is not None
                else [None] * room.scale_length
            )
            owner_id = rr.owner_team_id if rr is not None else None
            for pid in pids:
                battle.remove_player(eliminated_team_id, pid)
                att = runtime.active_attempts.pop(pid, None)
                if att is not None:
                    att.cancel_timer()
                    notifications.append(
                        (
                            pid,
                            {
                                "attempt_id": att.attempt_id,
                                "reason": "answered",
                                "forfeited": False,
                                "is_correct": False,
                                "region_id": rid,
                                "scale_cells": scale_cells,
                                "owner_team_id": owner_id,
                                "battle_ended": True,
                                "battle_end_reason": "lost",
                                "cooldown_seconds": 0,
                                "cooldown_until": None,
                                "server_time": format_iso_utc(self.now()),
                                "next_question": None,
                            },
                        )
                    )

        for rid in sorted(affected_regions):
            rr = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id=rid).first()
            if rr is not None:
                region_updates.append(
                    self._build_region_updated_payload_unlocked(
                        room, runtime, rr, captured=False, captured_by=None, eliminated_id=None, event=None
                    )
                )
        return notifications, region_updates

    def _evict_borderless_attackers_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        now: datetime,
    ) -> tuple[list[tuple[int, dict]], list[dict]]:
        """Выводит атакующих игроков без штрафа, если их команда потеряла единственную границу.

        Проверяет только обычные регионы (исключая RU-KGD) и только атакующих игроков
        (owner_team_id != team_id). Шкала контроля региона не изменяется.
        """
        access_lost_notifs: list[tuple[int, dict]] = []
        region_updates: list[dict] = []
        affected_regions: set[str] = set()

        owned_by_team: dict[int, set[str]] = {}
        regions_by_id: dict[str, RoomRegion] = {}
        for rr in db.session.query(RoomRegion).filter_by(room_id=room.id).all():
            regions_by_id[rr.region_id] = rr
            if rr.owner_team_id is not None:
                owned_by_team.setdefault(rr.owner_team_id, set()).add(rr.region_id)

        for rid, battle in list(runtime.region_battles.items()):
            if rid == KALININGRAD_ID:
                continue
            rr = regions_by_id.get(rid)
            if rr is None:
                continue

            neighbors = set(self.graph.neighbors(rid))
            region_name = self.graph.get(rid).name

            for tid in list(battle.slots.keys()):
                if rr.owner_team_id == tid:
                    continue

                team_owned = owned_by_team.get(tid, set())
                if team_owned & neighbors:
                    continue

                pids = list(battle.slots.get(tid, ()))
                if not pids:
                    continue
                affected_regions.add(rid)
                for pid in pids:
                    battle.remove_player(tid, pid)
                    att = runtime.active_attempts.pop(pid, None)
                    if att is not None:
                        att.cancel_timer()
                    access_lost_notifs.append(
                        (
                            pid,
                            {
                                "region_id": rid,
                                "region_name": region_name,
                                "reason": "border_lost",
                                "message": (
                                    "Ваша команда потеряла единственный граничащий регион — "
                                    "вы возвращены на карту без штрафа"
                                ),
                                "server_time": format_iso_utc(now),
                            },
                        )
                    )

        for rid in sorted(affected_regions):
            rr = regions_by_id.get(rid)
            if rr is not None:
                region_updates.append(
                    self._build_region_updated_payload_unlocked(
                        room,
                        runtime,
                        rr,
                        captured=False,
                        captured_by=None,
                        eliminated_id=None,
                        event=None,
                    )
                )
        return access_lost_notifs, region_updates

    # ------------------------------------------------------------------
    # Фаза В: ивент «Калининград» (блиц 60 с)
    # ------------------------------------------------------------------

    def start_kaliningrad(self, room_code: str) -> dict:
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        closed_notifications: list[tuple[int, dict]] = []

        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "playing" or room.kaliningrad_status != "idle":
                raise GameError(
                    "KALININGRAD_UNAVAILABLE",
                    "Блиц «Калининград» доступен только один раз во время основной игры",
                    409,
                )

            now = self.now()
            duration = self.kaliningrad_duration_seconds
            ends_at = now + timedelta(seconds=duration)

            room.kaliningrad_status = "active"
            room.kaliningrad_ends_at = ends_at
            room.kaliningrad_winner_team_id = None

            # Обнуляем очки блица (на всякий случай)
            teams = db.session.query(Team).filter_by(room_id=room.id).all()
            for t in teams:
                t.kaliningrad_score = 0
                t.kaliningrad_last_score_at = None

            # Закрываем открытые обычные модалки БЕЗ штрафа (шкалы остаются нетронутыми)
            cancelled = runtime.cancel_all_attempt_timers(mode="region")
            region_rows_by_id = {
                rr.region_id: rr
                for rr in db.session.query(RoomRegion).filter_by(room_id=room.id).all()
            }
            for att in cancelled:
                rr = region_rows_by_id.get(att.region_id)
                scale_cells = (
                    build_scale_cells(rr.scale_team_id, rr.scale_value, room.scale_length)
                    if rr is not None
                    else [None] * room.scale_length
                )
                closed_notifications.append(
                    (
                        att.player_id,
                        {
                            "attempt_id": att.attempt_id,
                            "reason": "answered",
                            "is_correct": False,
                            "region_id": att.region_id,
                            "scale_cells": scale_cells,
                            "owner_team_id": rr.owner_team_id if rr is not None else None,
                            "battle_ended": True,
                            "battle_end_reason": "kaliningrad_started",
                            "cooldown_seconds": 0,
                            "cooldown_until": None,
                            "server_time": format_iso_utc(now),
                            "next_question": None,
                        },
                    )
                )
            for battle in runtime.region_battles.values():
                battle.clear()

            db.session.commit()

            # Общий 20-минутный таймер игры НЕ останавливаем — он продолжает идти!
            handle = self._schedule_timer(
                duration,
                lambda c=code: self.finish_kaliningrad(c),
            )
            runtime.set_kaliningrad_timer(handle)

            started_payload = {
                "ends_at": format_iso_utc(ends_at),
                "duration_seconds": duration,
                "server_time": format_iso_utc(now),
            }
            snapshot = self._build_snapshot_unlocked(room, runtime)

        for pid, payload in closed_notifications:
            self._emit_to_player(runtime, pid, "question:result", payload)
        self._emit_to_room(code, "kaliningrad:started", started_payload)
        self._emit_to_room(code, "room:state", snapshot)
        return snapshot

    def _issue_kaliningrad_attempt_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
        player_id: int,
        team_id: int,
    ) -> ActiveAttempt | None:
        now = self.now()
        kgd_ends = ensure_utc(room.kaliningrad_ends_at)
        if kgd_ends is not None and now >= kgd_ends:
            return None

        question = self._pick_question_for_team_unlocked(
            room, runtime, team_id, KALININGRAD_ID
        )
        cd_until = runtime.get_active_cooldown(player_id, now)
        available_at = cd_until if cd_until is not None else now
        raw_expires = available_at + timedelta(seconds=self.question_timeout_seconds)
        expires_at = min(raw_expires, kgd_ends) if kgd_ends is not None else raw_expires
        remaining_secs = max(0.0, (expires_at - now).total_seconds())
        duration_secs = max(1, int(math.ceil(remaining_secs)))

        attempt_id = str(uuid.uuid4())
        region_info = self.graph.get(KALININGRAD_ID)

        attempt = ActiveAttempt(
            attempt_id=attempt_id,
            mode="kaliningrad",
            region_id=KALININGRAD_ID,
            region_name=region_info.name,
            player_id=player_id,
            team_id=team_id,
            question_id=question.id,
            question_public=question.to_public_dict(),
            correct_index=question.correct_index,
            expires_at=expires_at,
            duration_seconds=duration_secs,
            cooldown_until=cd_until,
        )
        prev = runtime.active_attempts.get(player_id)
        if prev is not None:
            prev.cancel_timer()
        runtime.active_attempts[player_id] = attempt

        attempt.timer = self._schedule_timer(
            remaining_secs,
            lambda c=room.code, aid=attempt_id: self.handle_question_timeout(c, aid),
        )
        return attempt

    def enter_kaliningrad(
        self,
        room_code: str,
        player_id: int,
        *,
        preferred_sid: str | None = None,
    ) -> tuple[dict, dict]:
        """Вход игрока активной команды в блиц «Калининград» (без лимита 2 чел)."""
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)

        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "playing" or room.kaliningrad_status != "active":
                raise GameError(
                    "KALININGRAD_UNAVAILABLE",
                    "Блиц «Калининград» сейчас не активен",
                    409,
                )

            player = self._get_player_or_raise(room, player_id)
            if player.team_id is None:
                raise GameError("FORBIDDEN", "Игрок не состоит в команде", 403)
            team = db.session.get(Team, player.team_id)
            if team is None or team.is_eliminated:
                raise GameError("FORBIDDEN", "Выбывшая команда не может участвовать в блице", 403)

            now = self.now()
            kgd_ends = ensure_utc(room.kaliningrad_ends_at)
            if kgd_ends is not None and now >= kgd_ends:
                raise GameError("KALININGRAD_UNAVAILABLE", "Время блица уже истекло", 409)

            existing = runtime.active_attempts.get(player.id)
            if (
                existing is not None
                and existing.mode == "kaliningrad"
                and now <= existing.expires_at
            ):
                attempt = existing
            else:
                attempt = self._issue_kaliningrad_attempt_unlocked(
                    room, runtime, player.id, team.id
                )
                if attempt is None:
                    raise GameError("KALININGRAD_UNAVAILABLE", "Время блица уже истекло", 409)
                db.session.commit()

            cd_until = runtime.get_active_cooldown(player.id, now)
            q_payload = attempt.to_payload(
                now, own_team_score=team.kaliningrad_score, cooldown_until=cd_until
            )
            score_payload = {"team_id": team.id, "score": team.kaliningrad_score}

        self._emit_to_player(
            runtime, player_id, "kaliningrad:question", q_payload, preferred_sid=preferred_sid
        )
        self._emit_to_player(
            runtime, player_id, "kaliningrad:team_score", score_payload, preferred_sid=preferred_sid
        )
        return q_payload, score_payload

    def answer_kaliningrad(
        self,
        room_code: str,
        player_id: int,
        attempt_id: str,
        option_index: int,
        *,
        preferred_sid: str | None = None,
    ) -> tuple[dict, dict | None]:
        """Обработка ответа в блице «Калининград».

        При верном ответе обновляет счёт и рассылает kaliningrad:team_score
        СТРОГО в room:{code}:team:{team_id}.
        """
        if not isinstance(attempt_id, str) or not attempt_id.strip():
            raise GameError("VALIDATION_ERROR", "Некорректный attempt_id", 400)
        if not isinstance(option_index, int) or isinstance(option_index, bool) or not (0 <= option_index <= 3):
            raise GameError("VALIDATION_ERROR", "option_index должен быть от 0 до 3", 400)

        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)

        with runtime.lock:
            room = self._get_room_or_raise(code)
            if room.status != "playing" or room.kaliningrad_status != "active":
                raise GameError("QUESTION_EXPIRED", "Блиц «Калининград» уже завершён", 409)

            now = self.now()
            kgd_ends = ensure_utc(room.kaliningrad_ends_at)
            if kgd_ends is not None and now > kgd_ends:
                raise GameError("QUESTION_EXPIRED", "Время блица уже истекло", 409)

            attempt = runtime.active_attempts.get(player_id)
            if (
                attempt is None
                or attempt.mode != "kaliningrad"
                or attempt.attempt_id != attempt_id
                or now > attempt.expires_at
            ):
                raise GameError("QUESTION_EXPIRED", "Время на ответ истекло или вопрос уже закрыт", 409)

            cd_until = runtime.get_active_cooldown(player_id, now)
            if cd_until is not None:
                rem = max(1, int(math.ceil((cd_until - now).total_seconds())))
                raise GameError(
                    "ANSWER_COOLDOWN",
                    f"Подождите {rem} сек. перед следующим ответом",
                    409,
                )

            attempt.cancel_timer()
            runtime.active_attempts.pop(player_id, None)

            player = self._get_player_or_raise(room, player_id)
            team = db.session.get(Team, attempt.team_id)
            if team is None or team.is_eliminated:
                raise GameError("FORBIDDEN", "Команда не участвует в блице", 403)

            is_correct = option_index == attempt.correct_index
            player.total_answers += 1
            score_payload: dict | None = None
            cooldown_until: datetime | None = None
            if is_correct:
                player.correct_answers += 1
                team.kaliningrad_score += 1
                team.kaliningrad_last_score_at = now
                score_payload = {"team_id": team.id, "score": team.kaliningrad_score}
            elif self.kaliningrad_cooldown_seconds > 0:
                cooldown_until = runtime.set_cooldown(
                    player.id,
                    now + timedelta(seconds=self.kaliningrad_cooldown_seconds),
                )

            next_att = self._issue_kaliningrad_attempt_unlocked(
                room, runtime, player.id, team.id
            )
            db.session.commit()

            next_q_payload = (
                next_att.to_payload(
                    now,
                    own_team_score=team.kaliningrad_score,
                    cooldown_until=runtime.get_active_cooldown(player.id, now),
                )
                if next_att is not None
                else None
            )
            cd_secs, cd_iso = self._cooldown_fields(cooldown_until, now)
            result_payload = {
                "attempt_id": attempt.attempt_id,
                "reason": "answered",
                "forfeited": False,
                "is_correct": is_correct,
                "own_team_score": team.kaliningrad_score,
                "cooldown_seconds": cd_secs,
                "cooldown_until": cd_iso,
                "server_time": format_iso_utc(now),
                "next_question": next_q_payload,
            }
            team_id_for_emit = team.id

        self._emit_to_player(
            runtime, player_id, "kaliningrad:result", result_payload, preferred_sid=preferred_sid
        )
        if score_payload is not None:
            # Приватная отправка счёта ТОЛЬКО в комнату своей команды!
            self._emit_to_team(code, team_id_for_emit, "kaliningrad:team_score", score_payload)

        return result_payload, score_payload

    def _resolve_kaliningrad_timeout_locked(
        self,
        room: Room,
        runtime: RoomRuntime,
        attempt: ActiveAttempt,
    ) -> dict | None:
        attempt.cancel_timer()
        runtime.active_attempts.pop(attempt.player_id, None)

        if room.kaliningrad_status != "active":
            return None

        player = db.session.get(Player, attempt.player_id)
        team = db.session.get(Team, attempt.team_id)
        if player is None or team is None:
            return None

        now = self.now()
        player.total_answers += 1
        cooldown_until: datetime | None = None
        if self.kaliningrad_cooldown_seconds > 0:
            cooldown_until = runtime.set_cooldown(
                player.id,
                now + timedelta(seconds=self.kaliningrad_cooldown_seconds),
            )
        next_q_payload: dict | None = None
        if runtime.is_player_online(attempt.player_id):
            next_att = self._issue_kaliningrad_attempt_unlocked(
                room, runtime, player.id, team.id
            )
            if next_att is not None:
                next_q_payload = next_att.to_payload(
                    now,
                    own_team_score=team.kaliningrad_score,
                    cooldown_until=runtime.get_active_cooldown(player.id, now),
                )
        db.session.commit()

        cd_secs, cd_iso = self._cooldown_fields(cooldown_until, now)
        result_payload = {
            "attempt_id": attempt.attempt_id,
            "reason": "timeout",
            "forfeited": False,
            "is_correct": False,
            "own_team_score": team.kaliningrad_score,
            "cooldown_seconds": cd_secs,
            "cooldown_until": cd_iso,
            "server_time": format_iso_utc(now),
            "next_question": next_q_payload,
        }
        self._emit_to_player(runtime, attempt.player_id, "kaliningrad:result", result_payload)
        return result_payload

    def forfeit_question(
        self,
        room_code: str,
        player_id: int,
        *,
        attempt_id: str | None = None,
        question_id: int | None = None,
        reason: str = "left_page",
        preferred_sid: str | None = None,
    ) -> dict | None:
        """Принудительный зачёт текущего открытого вопроса как неверного (уход со страницы).

        Идемпотентен: если вопрос неактивен, уже отвечен, истёк, не совпадает по
        attempt_id/question_id или игрок находится в штрафной паузе — безопасно
        игнорируется и возвращает None без повторного штрафа.
        """
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)

        # Нормализуем причину (для анти-чита всегда "left_page")
        effective_reason = "left_page" if (reason or "left_page") == "left_page" else "left_page"

        with runtime.lock:
            room = db.session.query(Room).filter_by(code=code).first()
            if room is None or room.status != "playing":
                return None

            now = self.now()
            attempt = runtime.active_attempts.get(player_id)
            if attempt is None or now > attempt.expires_at:
                return None

            # Проверяем совпадение attempt_id и/или question_id (защита от повторного вызова)
            if attempt_id is not None:
                if not isinstance(attempt_id, str) or attempt.attempt_id != attempt_id.strip():
                    return None
            if question_id is not None:
                if isinstance(question_id, bool) or not isinstance(question_id, int):
                    return None
                if attempt.question_id != question_id:
                    return None

            # Если игрок сейчас в кулдауне — следующий вопрос ещё не активен для ответа
            if runtime.get_active_cooldown(player_id, now) is not None:
                return None

            if attempt.mode == "region":
                if room.kaliningrad_status == "active":
                    return None
                result_payload, _ = self._resolve_region_attempt_locked(
                    room=room,
                    runtime=runtime,
                    attempt=attempt,
                    is_correct=False,
                    reason=effective_reason,
                    preferred_sid=preferred_sid,
                )
                return result_payload

            # Режим блица «Калининград»
            if room.kaliningrad_status != "active":
                return None
            kgd_ends = ensure_utc(room.kaliningrad_ends_at)
            if kgd_ends is not None and now > kgd_ends:
                return None

            attempt.cancel_timer()
            runtime.active_attempts.pop(player_id, None)

            player = db.session.get(Player, player_id)
            team = db.session.get(Team, attempt.team_id)
            if player is None or team is None or team.is_eliminated:
                return None

            player.total_answers += 1
            cooldown_until: datetime | None = None
            if self.kaliningrad_cooldown_seconds > 0:
                cooldown_until = runtime.set_cooldown(
                    player.id,
                    now + timedelta(seconds=self.kaliningrad_cooldown_seconds),
                )

            next_att = self._issue_kaliningrad_attempt_unlocked(
                room, runtime, player.id, team.id
            )
            db.session.commit()

            next_q_payload = (
                next_att.to_payload(
                    now,
                    own_team_score=team.kaliningrad_score,
                    cooldown_until=runtime.get_active_cooldown(player.id, now),
                )
                if next_att is not None
                else None
            )
            cd_secs, cd_iso = self._cooldown_fields(cooldown_until, now)
            result_payload = {
                "attempt_id": attempt.attempt_id,
                "reason": effective_reason,
                "forfeited": True,
                "is_correct": False,
                "own_team_score": team.kaliningrad_score,
                "cooldown_seconds": cd_secs,
                "cooldown_until": cd_iso,
                "server_time": format_iso_utc(now),
                "next_question": next_q_payload,
            }

        self._emit_to_player(
            runtime, player_id, "kaliningrad:result", result_payload, preferred_sid=preferred_sid
        )
        return result_payload

    def finish_kaliningrad(self, room_code: str) -> dict | None:
        """Завершает блиц «Калининград», определяет победителя и навсегда блокирует RU-KGD."""
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)

        with runtime.lock:
            room = db.session.query(Room).filter_by(code=code).first()
            if room is None or room.kaliningrad_status != "active":
                return None

            payload = self._finalize_kaliningrad_unlocked(room, runtime)
            db.session.commit()

        self._emit_to_room(code, "kaliningrad:ended", payload)
        return payload

    def _finalize_kaliningrad_unlocked(
        self,
        room: Room,
        runtime: RoomRuntime,
    ) -> dict:
        runtime.set_kaliningrad_timer(None)
        runtime.cancel_all_attempt_timers(mode="kaliningrad")

        teams = (
            db.session.query(Team)
            .filter_by(room_id=room.id)
            .order_by(Team.slot_index.asc())
            .all()
        )
        scoring_teams = [t for t in teams if not t.is_eliminated and t.kaliningrad_score > 0]
        max_dt = datetime.max.replace(tzinfo=timezone.utc)
        scoring_teams.sort(
            key=lambda t: (
                -t.kaliningrad_score,
                ensure_utc(t.kaliningrad_last_score_at) or max_dt,
                t.slot_index,
            )
        )

        rr_kgd = (
            db.session.query(RoomRegion)
            .filter_by(room_id=room.id, region_id=KALININGRAD_ID)
            .one()
        )

        winner_team_id: int | None = None
        if scoring_teams:
            winner = scoring_teams[0]
            winner_team_id = winner.id
            rr_kgd.owner_team_id = winner.id
            rr_kgd.scale_team_id = winner.id
            rr_kgd.scale_value = room.scale_length
            rr_kgd.is_locked = True
            ev = self._add_event(
                room,
                "kaliningrad_won",
                f"Команда «{winner.name}» выиграла блиц и получила Калининградскую область навсегда!",
                {"team_id": winner.id, "region_id": KALININGRAD_ID, "score": winner.kaliningrad_score},
            )
        else:
            rr_kgd.owner_team_id = None
            rr_kgd.scale_team_id = None
            rr_kgd.scale_value = 0
            rr_kgd.is_locked = True
            ev = self._add_event(
                room,
                "kaliningrad_draw",
                "В блице за Калининград никто не набрал очков — область осталась нейтральной и заблокирована.",
                {"region_id": KALININGRAD_ID},
            )

        room.kaliningrad_status = "finished"
        room.kaliningrad_winner_team_id = winner_team_id

        scores = self._serialize_kaliningrad_scores(room)
        return {
            "winner_team_id": winner_team_id,
            "scores": scores,
            "region": self._serialize_region(rr_kgd, room.scale_length, runtime),
            "event": self._serialize_event(ev),
            "teams": self._serialize_teams(room),
        }

    # ------------------------------------------------------------------
    # Фаза Г: завершение игры и двойной лидерборд
    # ------------------------------------------------------------------

    def finish_game(self, room_code: str, *, reason: str = "admin") -> dict:
        code = (room_code or "").strip().upper()
        runtime = self.registry.get_room(code)
        closed_notifications: list[tuple[int, dict]] = []
        kaliningrad_ended_payload: dict | None = None

        with runtime.lock:
            room = self._get_room_or_raise(code)
            if reason == "admin" and room.status not in ("starting_selection", "playing"):
                raise GameError(
                    "INVALID_PHASE",
                    "Завершить игру можно только в фазе выбора старта или основной игры",
                    409,
                )
            if room.status == "finished":
                snapshot = self._build_snapshot_unlocked(room, runtime)
                leaderboard = self._build_leaderboard_unlocked(room, self.now())
                return {"room": snapshot, "leaderboard": leaderboard}

            runtime.set_selection_timer(None)
            runtime.set_game_timer(None)

            # Если игра завершилась во время активного блица «Калининград» — подводим его итог
            if room.kaliningrad_status == "active":
                kaliningrad_ended_payload = self._finalize_kaliningrad_unlocked(room, runtime)
            else:
                runtime.set_kaliningrad_timer(None)

            cancelled_region = runtime.cancel_all_attempt_timers(mode="region")
            runtime.cancel_all_attempt_timers(mode=None)
            region_rows_by_id = {
                rr.region_id: rr
                for rr in db.session.query(RoomRegion).filter_by(room_id=room.id).all()
            }
            for att in cancelled_region:
                rr = region_rows_by_id.get(att.region_id)
                scale_cells = (
                    build_scale_cells(rr.scale_team_id, rr.scale_value, room.scale_length)
                    if rr is not None
                    else [None] * room.scale_length
                )
                closed_notifications.append(
                    (
                        att.player_id,
                        {
                            "attempt_id": att.attempt_id,
                            "reason": "answered",
                            "is_correct": False,
                            "region_id": att.region_id,
                            "scale_cells": scale_cells,
                            "owner_team_id": rr.owner_team_id if rr is not None else None,
                            "battle_ended": True,
                            "battle_end_reason": "game_finished",
                            "cooldown_seconds": 0,
                            "cooldown_until": None,
                            "server_time": format_iso_utc(self.now()),
                            "next_question": None,
                        },
                    )
                )
            for battle in runtime.region_battles.values():
                battle.clear()
            runtime.selection_votes.clear()
            runtime.player_cooldowns.clear()

            now = self.now()
            room.status = "finished"
            self._add_event(
                room,
                "game_finished",
                "Игра завершена! Подведены итоговые результаты.",
                {"reason": reason},
            )
            db.session.commit()

            snapshot = self._build_snapshot_unlocked(room, runtime)
            leaderboard = self._build_leaderboard_unlocked(room, now)
            finished_payload = {
                "room": snapshot,
                "leaderboard": leaderboard,
            }

        if kaliningrad_ended_payload is not None:
            self._emit_to_room(code, "kaliningrad:ended", kaliningrad_ended_payload)
        for pid, payload in closed_notifications:
            self._emit_to_player(runtime, pid, "question:result", payload)
        self._emit_to_room(code, "game:finished", finished_payload)
        return finished_payload


def get_game_engine(app: Flask) -> GameEngine:
    return app.extensions["game_engine"]
