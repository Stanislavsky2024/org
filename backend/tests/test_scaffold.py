"""Смоук-тесты каркаса БД, моделей и базовых API-эндпоинтов."""

import json
from pathlib import Path

from app.extensions import db
from app.game.graph import load_region_graph
from app.models import (
    GameEvent,
    Player,
    Question,
    Room,
    RoomRegion,
    Team,
    TeamUsedQuestion,
    compute_text_hash,
)


def test_health_and_regions_endpoints(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.get_json() == {"status": "ok", "questions_count": 0}

    res_regions = client.get("/api/regions")
    assert res_regions.status_code == 200
    data = res_regions.get_json()
    assert len(data["regions"]) == 82


def test_models_crud_and_question_hides_correct_index(app):
    room = Room(code="TEST01", team_count=2, max_players_per_team=5, scale_length=3, duration_seconds=1200)
    db.session.add(room)
    db.session.flush()

    team = Team(room_id=room.id, slot_index=0, name="Красные", color="#EF4444")
    db.session.add(team)
    db.session.flush()

    player = Player(room_id=room.id, team_id=team.id, first_name="Иван", last_name="Петров")
    question = Question(
        region_id="RU-MOS",
        category="history",
        text="В каком году основана Москва?",
        options_json=["1147", "1242", "1380", "1703"],
        correct_index=0,
        text_hash=compute_text_hash("В каком году основана Москва?"),
    )
    rr = RoomRegion(room_id=room.id, region_id="RU-MOS", owner_team_id=team.id, scale_team_id=team.id, scale_value=3)
    ev = GameEvent(room_id=room.id, event_type="start_locked", message="Старт", payload_json={"region_id": "RU-MOS"})
    db.session.add_all([player, question, rr, ev])
    db.session.flush()

    used = TeamUsedQuestion(room_id=room.id, team_id=team.id, question_id=question.id)
    db.session.add(used)
    db.session.commit()

    public_q = question.to_public_dict()
    assert "correct_index" not in public_q
    assert public_q["options"] == ["1147", "1242", "1380", "1703"]
    assert db.session.query(RoomRegion).filter_by(room_id=room.id).count() == 1


def test_frontend_map_json_matches_regions_json():
    map_path = Path(__file__).resolve().parents[2] / "frontend" / "src" / "data" / "russiaMapData.json"
    assert map_path.exists(), "russiaMapData.json должен быть сгенерирован скриптом normalize_svg.py"

    map_data = json.loads(map_path.read_text(encoding="utf-8"))
    graph = load_region_graph()

    assert map_data["regions_count"] == 82
    assert set(map_data["regions"].keys()) == set(graph.region_ids)
    for rid, item in map_data["regions"].items():
        assert item["paths"], f"Пустая геометрия у {rid}"
        assert len(item["centroid"]) == 2
        assert item["tricolor_band"] in ("white", "blue", "red")
        assert item["callout"] is None


def test_auto_seed_questions_populates_empty_db_on_startup(tmp_path):
    from app import create_app, seed_questions_if_empty

    db_path = tmp_path / "auto_seed.db"
    seeded_app = create_app(
        {
            "TESTING": True,
            "AUTO_SEED_QUESTIONS": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_path.as_posix()}",
            "SECRET_KEY": "test-secret",
            "ADMIN_PASSWORD": "test-password",
            "SOCKETIO_ASYNC_MODE": "threading",
            "ENABLE_BACKGROUND_TIMERS": False,
        }
    )
    with seeded_app.app_context():
        res = seeded_app.test_client().get("/api/health")
        assert res.status_code == 200
        body = res.get_json()
        assert body["status"] == "ok"
        assert body["questions_count"] == 6150
        # Повторный вызов идемпотентен и не добавляет дубликаты
        assert seed_questions_if_empty() == 0
        db.session.remove()
