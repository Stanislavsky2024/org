"""Общие фикстуры pytest для бэкенда."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.extensions import db as _db
from app.game.engine import get_game_engine
from app.models import Question, compute_text_hash


class FakeClock:
    """Управляемые UTC-часы для детерминированного тестирования таймеров и тай-брейков."""

    def __init__(self, start: datetime | None = None) -> None:
        self.current: datetime = start or datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> datetime:
        self.current = self.current + timedelta(seconds=seconds)
        return self.current


@pytest.fixture()
def app():
    application = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "SECRET_KEY": "test-secret",
            "ADMIN_PASSWORD": "test-password",
            "SOCKETIO_ASYNC_MODE": "threading",
            "ENABLE_BACKGROUND_TIMERS": False,
        }
    )
    with application.app_context():
        _db.create_all()
        yield application
        get_game_engine(application).shutdown()
        _db.session.remove()
        _db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def engine(app):
    return get_game_engine(app)


@pytest.fixture()
def fake_clock(engine):
    clock = FakeClock()
    engine.clock = clock
    return clock


@pytest.fixture()
def admin_token(client):
    res = client.post("/api/admin/login", json={"password": "test-password"})
    assert res.status_code == 200
    return res.get_json()["token"]


@pytest.fixture()
def admin_headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture()
def seed_questions(app):
    """Помощник для наполнения тестовыми вопросами по указанным регионам."""

    def _seed(region_ids: list[str], per_region: int = 5) -> dict[str, list[Question]]:
        created: dict[str, list[Question]] = {}
        for rid in region_ids:
            q_list: list[Question] = []
            for idx in range(per_region):
                text = f"Тестовый вопрос #{idx + 1} по региону {rid}?"
                q = Question(
                    region_id=rid,
                    category="geography",
                    text=text,
                    options_json=[f"Вариант A ({idx})", f"Вариант B ({idx})", f"Вариант C ({idx})", f"Вариант D ({idx})"],
                    correct_index=idx % 4,
                    text_hash=compute_text_hash(text),
                )
                _db.session.add(q)
                q_list.append(q)
            created[rid] = q_list
        _db.session.commit()
        return created

    return _seed
