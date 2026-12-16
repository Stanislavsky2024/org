"""Потокобезопасные структуры in-memory состояния комнат, слотов, таймеров и сокет-сессий."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_iso_utc(dt: datetime | None) -> str | None:
    utc_dt = ensure_utc(dt)
    if utc_dt is None:
        return None
    return utc_dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class GameError(Exception):
    """Доменная ошибка игровой логики с кодом из docs/PROTOCOL.md и HTTP-статусом."""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class TimerHandle:
    """Обёртка над daemon threading.Timer с идемпотентной отменой."""

    def __init__(self, delay_seconds: float, callback: Callable[[], None]) -> None:
        self._cancelled = False
        self._lock = threading.Lock()
        self._callback = callback
        delay = max(0.0, float(delay_seconds))
        self._timer = threading.Timer(delay, self._run)
        self._timer.daemon = True

    def start(self) -> "TimerHandle":
        self._timer.start()
        return self

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
        self._timer.cancel()

    def _run(self) -> None:
        with self._lock:
            if self._cancelled:
                return
        self._callback()


@dataclass
class ActiveAttempt:
    """Активный незавершённый вопрос игрока (обычный режим или блиц «Калининград»)."""

    attempt_id: str
    mode: str  # "region" | "kaliningrad"
    region_id: str
    region_name: str
    player_id: int
    team_id: int
    question_id: int
    question_public: dict
    correct_index: int
    expires_at: datetime
    duration_seconds: int
    cooldown_until: datetime | None = None
    timer: TimerHandle | None = None

    def cancel_timer(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def to_payload(
        self,
        server_time: datetime,
        own_team_score: int | None = None,
        cooldown_until: datetime | None = None,
    ) -> dict:
        server_utc = ensure_utc(server_time) or utcnow()
        effective_cd = ensure_utc(
            cooldown_until if cooldown_until is not None else self.cooldown_until
        )
        if effective_cd is not None and effective_cd > server_utc:
            cd_seconds = max(1, int(math.ceil((effective_cd - server_utc).total_seconds())))
            cd_iso = format_iso_utc(effective_cd)
        else:
            cd_seconds = 0
            cd_iso = None

        payload = {
            "attempt_id": self.attempt_id,
            "mode": self.mode,
            "region_id": self.region_id,
            "region_name": self.region_name,
            "question": dict(self.question_public),
            "expires_at": format_iso_utc(self.expires_at),
            "duration_seconds": self.duration_seconds,
            "cooldown_seconds": cd_seconds,
            "cooldown_until": cd_iso,
            "server_time": format_iso_utc(server_utc),
        }
        if self.mode == "kaliningrad":
            payload["own_team_score"] = 0 if own_team_score is None else int(own_team_score)
        return payload


@dataclass
class RegionBattleRuntime:
    """Активные слоты игроков по конкретному субъекту РФ."""

    slots: dict[int, set[int]] = field(default_factory=dict)
    team_order: list[int] = field(default_factory=list)

    def add_player(self, team_id: int, player_id: int) -> None:
        bucket = self.slots.setdefault(team_id, set())
        bucket.add(player_id)
        if team_id not in self.team_order:
            self.team_order.append(team_id)

    def remove_player(self, team_id: int, player_id: int) -> bool:
        bucket = self.slots.get(team_id)
        if not bucket or player_id not in bucket:
            return False
        bucket.discard(player_id)
        if not bucket:
            self.slots.pop(team_id, None)
            if team_id in self.team_order:
                self.team_order.remove(team_id)
        return True

    def active_teams(self) -> list[int]:
        return [tid for tid in self.team_order if self.slots.get(tid)]

    def player_count(self, team_id: int) -> int:
        return len(self.slots.get(team_id, ()))

    def has_player(self, team_id: int, player_id: int) -> bool:
        return player_id in self.slots.get(team_id, ())

    def all_players(self) -> list[tuple[int, int]]:
        result: list[tuple[int, int]] = []
        for tid in self.active_teams():
            for pid in sorted(self.slots.get(tid, ())):
                result.append((tid, pid))
        return result

    def clear(self) -> None:
        self.slots.clear()
        self.team_order.clear()

    def attacker_team_id(self, owner_team_id: int | None) -> int | None:
        active = self.active_teams()
        if owner_team_id is not None:
            for tid in active:
                if tid != owner_team_id:
                    return tid
            return None
        return active[0] if active else None

    def opponent_for(self, team_id: int, owner_team_id: int | None) -> int | None:
        """Возвращает ID команды-соперника для КА шкалы контроля, либо None в одиночном режиме."""
        if owner_team_id is not None:
            if team_id != owner_team_id:
                # На занятом регионе слот №1 закреплён за владельцем даже при 0 защитниках
                return owner_team_id
            # Владелец защищается от активного захватчика или восстанавливает шкалу в одиночку
            return self.attacker_team_id(owner_team_id)
        others = [tid for tid in self.active_teams() if tid != team_id]
        return others[0] if others else None

    def to_duel_dict(self, owner_team_id: int | None) -> dict:
        active = self.active_teams()
        if not active:
            return {
                "is_active": False,
                "teams": [],
                "attacker_team_id": None,
                "slots": {},
            }

        if owner_team_id is not None:
            attacker = self.attacker_team_id(owner_team_id)
            if attacker is not None:
                return {
                    "is_active": True,
                    "teams": [owner_team_id, attacker],
                    "attacker_team_id": attacker,
                    "slots": {
                        str(owner_team_id): self.player_count(owner_team_id),
                        str(attacker): self.player_count(attacker),
                    },
                }
            # Захватчики ушли, остались только защитники (или одиночное восстановление)
            return {
                "is_active": False,
                "teams": [owner_team_id],
                "attacker_team_id": None,
                "slots": {str(owner_team_id): self.player_count(owner_team_id)},
            }

        attacker = active[0]
        return {
            "is_active": True,
            "teams": list(active),
            "attacker_team_id": attacker,
            "slots": {str(tid): self.player_count(tid) for tid in active},
        }


@dataclass
class SocketSession:
    """Привязка Socket.IO SID к комнате и роли клиента."""

    sid: str
    room_code: str
    role: str  # "player" | "projector" | "admin"
    player_id: int | None = None
    team_id: int | None = None


@dataclass
class RoomRuntime:
    """In-memory состояние одной игровой комнаты, защищённое собственным RLock."""

    room_code: str
    lock: threading.RLock = field(default_factory=threading.RLock)

    # Фаза А: team_id -> {player_id: region_id}
    selection_votes: dict[int, dict[int, str]] = field(default_factory=dict)

    # Фаза Б: region_id -> RegionBattleRuntime
    region_battles: dict[str, RegionBattleRuntime] = field(default_factory=dict)

    # Активные вопросы: player_id -> ActiveAttempt
    active_attempts: dict[int, ActiveAttempt] = field(default_factory=dict)

    # Несбрасываемые кулдауны игроков после ошибки/таймаута: player_id -> UTC datetime
    player_cooldowns: dict[int, datetime] = field(default_factory=dict)

    # Подключённые сокеты игроков: player_id -> set[sid]
    player_sids: dict[int, set[str]] = field(default_factory=dict)

    # Таймеры фаз
    selection_timer: TimerHandle | None = None
    game_timer: TimerHandle | None = None
    kaliningrad_timer: TimerHandle | None = None

    def get_battle(self, region_id: str) -> RegionBattleRuntime:
        return self.region_battles.setdefault(region_id, RegionBattleRuntime())

    def register_player_sid(self, player_id: int, sid: str) -> None:
        self.player_sids.setdefault(player_id, set()).add(sid)

    def unregister_player_sid(self, player_id: int, sid: str) -> bool:
        """Удаляет sid игрока; возвращает True, если у игрока больше нет онлайн-подключений."""
        sids = self.player_sids.get(player_id)
        if not sids:
            return True
        sids.discard(sid)
        if not sids:
            self.player_sids.pop(player_id, None)
            return True
        return False

    def is_player_online(self, player_id: int) -> bool:
        return bool(self.player_sids.get(player_id))

    def get_player_sids(self, player_id: int) -> list[str]:
        return list(self.player_sids.get(player_id, ()))

    def get_active_cooldown(self, player_id: int, now: datetime) -> datetime | None:
        now_utc = ensure_utc(now) or utcnow()
        cd = ensure_utc(self.player_cooldowns.get(player_id))
        if cd is None:
            return None
        if cd <= now_utc:
            self.player_cooldowns.pop(player_id, None)
            return None
        return cd

    def set_cooldown(self, player_id: int, until: datetime) -> datetime:
        until_utc = ensure_utc(until) or utcnow()
        existing = ensure_utc(self.player_cooldowns.get(player_id))
        if existing is not None and existing > until_utc:
            return existing
        self.player_cooldowns[player_id] = until_utc
        return until_utc

    def set_selection_timer(self, handle: TimerHandle | None) -> None:
        if self.selection_timer is not None:
            self.selection_timer.cancel()
        self.selection_timer = handle

    def set_game_timer(self, handle: TimerHandle | None) -> None:
        if self.game_timer is not None:
            self.game_timer.cancel()
        self.game_timer = handle

    def set_kaliningrad_timer(self, handle: TimerHandle | None) -> None:
        if self.kaliningrad_timer is not None:
            self.kaliningrad_timer.cancel()
        self.kaliningrad_timer = handle

    def cancel_all_attempt_timers(self, mode: str | None = None) -> list[ActiveAttempt]:
        cancelled: list[ActiveAttempt] = []
        for pid in list(self.active_attempts.keys()):
            attempt = self.active_attempts[pid]
            if mode is None or attempt.mode == mode:
                attempt.cancel_timer()
                cancelled.append(self.active_attempts.pop(pid))
        return cancelled

    def cancel_all_timers(self) -> None:
        self.set_selection_timer(None)
        self.set_game_timer(None)
        self.set_kaliningrad_timer(None)
        for attempt in list(self.active_attempts.values()):
            attempt.cancel_timer()


class RuntimeRegistry:
    """Потокобезопасный реестр RoomRuntime и активных Socket.IO сессий."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rooms: dict[str, RoomRuntime] = {}
        self._sessions: dict[str, SocketSession] = {}

    def get_room(self, room_code: str) -> RoomRuntime:
        code = room_code.strip().upper()
        with self._lock:
            runtime = self._rooms.get(code)
            if runtime is None:
                runtime = RoomRuntime(room_code=code)
                self._rooms[code] = runtime
            return runtime

    def set_session(self, session: SocketSession) -> SocketSession | None:
        with self._lock:
            prev = self._sessions.get(session.sid)
            self._sessions[session.sid] = session
            return prev

    def get_session(self, sid: str) -> SocketSession | None:
        with self._lock:
            return self._sessions.get(sid)

    def pop_session(self, sid: str) -> SocketSession | None:
        with self._lock:
            return self._sessions.pop(sid, None)

    def update_session_team(self, sid: str, team_id: int | None) -> None:
        with self._lock:
            session = self._sessions.get(sid)
            if session is not None:
                session.team_id = team_id

    def remove_room(self, room_code: str) -> None:
        code = room_code.strip().upper()
        with self._lock:
            runtime = self._rooms.pop(code, None)
            for sid in [s for s, sess in self._sessions.items() if sess.room_code == code]:
                self._sessions.pop(sid, None)
        if runtime is not None:
            with runtime.lock:
                runtime.cancel_all_timers()
                runtime.active_attempts.clear()
                runtime.player_cooldowns.clear()
                runtime.region_battles.clear()
                runtime.selection_votes.clear()
                runtime.player_sids.clear()

    def shutdown_all(self) -> None:
        with self._lock:
            rooms = list(self._rooms.values())
            self._sessions.clear()
        for runtime in rooms:
            with runtime.lock:
                runtime.cancel_all_timers()
                runtime.active_attempts.clear()
                runtime.player_cooldowns.clear()
                runtime.region_battles.clear()
                runtime.selection_votes.clear()
                runtime.player_sids.clear()
