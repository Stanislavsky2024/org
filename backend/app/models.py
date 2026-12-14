"""ORM-модели базы данных (совместимы с SQLite и PostgreSQL)."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def compute_text_hash(text: str) -> str:
    normalized = " ".join(text.strip().lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def generate_room_code(length: int = 6) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


TEAM_PALETTE: list[tuple[str, str]] = [
    ("Красные", "#EF4444"),
    ("Синие", "#3B82F6"),
    ("Зелёные", "#10B981"),
    ("Оранжевые", "#F97316"),
    ("Фиолетовые", "#8B5CF6"),
    ("Бирюзовые", "#06B6D4"),
    ("Розовые", "#EC4899"),
    ("Жёлтые", "#EAB308"),
    ("Индиго", "#6366F1"),
    ("Лаймовые", "#84CC16"),
    ("Коралловые", "#F43F5E"),
    ("Янтарные", "#D97706"),
]

VALID_QUESTION_CATEGORIES = frozenset(
    {"culture", "history", "economy", "statistics", "geography"}
)


class Question(db.Model):
    __tablename__ = "questions"
    __table_args__ = (
        UniqueConstraint("region_id", "text_hash", name="uq_questions_region_text_hash"),
        Index("ix_questions_region_id", "region_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    region_id: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="geography")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    options_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    correct_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    def to_public_dict(self) -> dict:
        """Сериализация вопроса для клиента (без correct_index!)."""
        return {
            "id": self.id,
            "category": self.category,
            "text": self.text,
            "options": list(self.options_json),
        }


class Room(db.Model):
    __tablename__ = "rooms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(12), unique=True, index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="lobby")
    team_count: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    max_players_per_team: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    scale_length: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=1200)

    selection_discussion_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    game_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    game_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    kaliningrad_status: Mapped[str] = mapped_column(String(16), nullable=False, default="idle")
    kaliningrad_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kaliningrad_winner_team_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    teams: Mapped[list["Team"]] = relationship(
        "Team", back_populates="room", cascade="all, delete-orphan", order_by="Team.slot_index"
    )
    players: Mapped[list["Player"]] = relationship(
        "Player", back_populates="room", cascade="all, delete-orphan"
    )
    regions: Mapped[list["RoomRegion"]] = relationship(
        "RoomRegion", back_populates="room", cascade="all, delete-orphan"
    )
    events: Mapped[list["GameEvent"]] = relationship(
        "GameEvent", back_populates="room", cascade="all, delete-orphan", order_by="GameEvent.id.desc()"
    )


class Team(db.Model):
    __tablename__ = "teams"
    __table_args__ = (
        UniqueConstraint("room_id", "slot_index", name="uq_teams_room_slot"),
        Index("ix_teams_room_id", "room_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    slot_index: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    color: Mapped[str] = mapped_column(String(16), nullable=False)
    start_region_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    start_region_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_eliminated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    kaliningrad_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    kaliningrad_last_score_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    room: Mapped[Room] = relationship("Room", back_populates="teams")
    players: Mapped[list["Player"]] = relationship("Player", back_populates="team")


class Player(db.Model):
    __tablename__ = "players"
    __table_args__ = (
        Index("ix_players_room_id", "room_id"),
        Index("ix_players_team_id", "team_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    first_name: Mapped[str] = mapped_column(String(64), nullable=False)
    last_name: Mapped[str] = mapped_column(String(64), nullable=False)
    session_token: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False, default=generate_session_token
    )
    correct_answers: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_answers: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    room: Mapped[Room] = relationship("Room", back_populates="players")
    team: Mapped[Team | None] = relationship("Team", back_populates="players")

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "team_id": self.team_id,
            "correct_answers": self.correct_answers,
        }


class RoomRegion(db.Model):
    __tablename__ = "room_regions"
    __table_args__ = (
        UniqueConstraint("room_id", "region_id", name="uq_room_regions_room_region"),
        Index("ix_room_regions_room_id", "room_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    region_id: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    scale_team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id", ondelete="SET NULL"), nullable=True)
    scale_value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    room: Mapped[Room] = relationship("Room", back_populates="regions")


class TeamUsedQuestion(db.Model):
    __tablename__ = "team_used_questions"
    __table_args__ = (
        UniqueConstraint("room_id", "team_id", "question_id", name="uq_team_used_question"),
        Index("ix_team_used_questions_lookup", "room_id", "team_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    question_id: Mapped[int] = mapped_column(ForeignKey("questions.id", ondelete="CASCADE"), nullable=False)


class GameEvent(db.Model):
    __tablename__ = "game_events"
    __table_args__ = (Index("ix_game_events_room_id", "room_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    room: Mapped[Room] = relationship("Room", back_populates="events")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "event_type": self.event_type,
            "message": self.message,
            "payload": self.payload_json or {},
            "created_at": self.created_at.isoformat().replace("+00:00", "Z"),
        }
