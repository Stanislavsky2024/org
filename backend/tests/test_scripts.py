"""Тесты для CLI-скриптов backend/scripts/seed_demo.py и generate_questions.py."""

from __future__ import annotations

import json

from sqlalchemy import func

from app import create_app
from app.extensions import db
from app.models import VALID_QUESTION_CATEGORIES, Question, compute_text_hash
from scripts.generate_questions import (
    DEFAULT_TEMPERATURE,
    GENERATION_CATEGORIES,
    build_system_prompt,
    build_user_prompt,
    load_regions,
    parse_and_validate_questions,
    parse_args,
    reset_questions,
)
from scripts.seed_demo import seed_demo


def test_seed_demo_populates_all_82_regions_and_kaliningrad_blitz(tmp_path):
    db_path = tmp_path / "test_seed.db"
    db_uri = f"sqlite:///{db_path.as_posix()}"

    stats = seed_demo(clear=True, test_config={"TESTING": True, "SQLALCHEMY_DATABASE_URI": db_uri})
    assert stats["regions"] == 82
    assert stats["kgd_count"] >= 50
    assert stats["inserted"] == 81 * 12 + stats["kgd_count"]

    # Повторный запуск не должен создавать дубликаты
    stats_again = seed_demo(clear=False, test_config={"TESTING": True, "SQLALCHEMY_DATABASE_URI": db_uri})
    assert stats_again["inserted"] == 0
    assert stats_again["total_in_db"] == stats["total_in_db"]

    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": db_uri})
    with app.app_context():
        counts = dict(
            db.session.query(Question.region_id, func.count(Question.id))
            .group_by(Question.region_id)
            .all()
        )
        assert len(counts) == 82
        assert counts["RU-KGD"] >= 50
        for rid, cnt in counts.items():
            if rid != "RU-KGD":
                assert cnt == 12, f"Ожидалось 12 вопросов для {rid}, получено {cnt}"

        for q in db.session.query(Question).all():
            assert q.category in VALID_QUESTION_CATEGORIES
            assert isinstance(q.options_json, list)
            assert len(q.options_json) == 4
            assert len(set(q.options_json)) == 4
            assert all(isinstance(opt, str) and opt.strip() for opt in q.options_json)
            assert 0 <= q.correct_index <= 3
            assert q.text_hash == compute_text_hash(q.text)


def test_generate_questions_prompts_for_merged_cities():
    regions = {r["id"]: r for r in load_regions()}
    assert len(regions) == 82

    mos_prompt = build_system_prompt(regions["RU-MOS"])
    len_prompt = build_system_prompt(regions["RU-LEN"])
    cr_prompt = build_system_prompt(regions["RU-CR"])

    assert "Москв" in mos_prompt
    assert "Санкт-Петербург" in len_prompt
    assert "Севастопол" in cr_prompt


def test_generate_questions_parse_and_deduplicate():
    seen: set[str] = set()
    payload = {
        "questions": [
            {
                "category": "history",
                "text": "В каком году основан город Калининград (Кёнигсберг)?",
                "options": ["1255", "1147", "1703", "1812"],
                "correct_index": 0,
            },
            # Дубликат по нормализованному тексту
            {
                "category": "history",
                "text": "  в каком году основан город калининград (кёнигсберг)? ",
                "options": ["1255", "1147", "1703", "1812"],
                "correct_index": 0,
            },
            # Неверная категория
            {
                "category": "sports",
                "text": "Некорректная категория вопроса для проверки фильтрации?",
                "options": ["А", "Б", "В", "Г"],
                "correct_index": 1,
            },
            # Неверное число вариантов
            {
                "category": "culture",
                "text": "Вопрос с тремя вариантами ответа для проверки валидации?",
                "options": ["А", "Б", "В"],
                "correct_index": 0,
            },
        ]
    }
    valid = parse_and_validate_questions(json.dumps(payload, ensure_ascii=False), "RU-KGD", seen)
    assert len(valid) == 1
    assert valid[0]["region_id"] == "RU-KGD"
    assert valid[0]["category"] == "history"
    assert valid[0]["correct_index"] == 0


def test_generate_questions_cli_defaults():
    args = parse_args([])
    assert args.count == 150
    assert args.region is None
    assert args.resume is False
    assert args.reset is False
    assert args.concurrency == 5
    assert args.batch_size == 15

    args_reset = parse_args(["--region", "RU-SVE", "--count", "5", "--reset"])
    assert args_reset.region == "RU-SVE"
    assert args_reset.count == 5
    assert args_reset.reset is True


def test_generate_questions_student_prompt_and_reset(tmp_path):
    regions = {r["id"]: r for r in load_regions()}
    sys_prompt = build_system_prompt(regions["RU-SVE"])
    user_prompt = build_user_prompt(regions["RU-SVE"], batch_size=5, focus_category="culture")

    assert "18–22" in sys_prompt
    assert "Уралвагонзавод" in sys_prompt
    assert "Павел Бажов" in sys_prompt
    assert "СТРОГО ЗАПРЕЩЕНО" in sys_prompt
    assert "statistics" not in GENERATION_CATEGORIES
    assert DEFAULT_TEMPERATURE == 0.55
    assert "18–22" in user_prompt

    db_path = tmp_path / "test_reset.db"
    db_uri = f"sqlite:///{db_path.as_posix()}"
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": db_uri})
    with app.app_context():
        for rid in ("RU-SVE", "RU-MOS"):
            txt = f"Тестовый вопрос по региону {rid}?"
            db.session.add(
                Question(
                    region_id=rid,
                    category="history",
                    text=txt,
                    options_json=["А", "Б", "В", "Г"],
                    correct_index=0,
                    text_hash=compute_text_hash(txt),
                )
            )
        db.session.commit()

        # Точечная очистка только RU-SVE
        deleted_sve = reset_questions("RU-SVE")
        assert deleted_sve == 1
        assert db.session.query(Question).filter_by(region_id="RU-SVE").count() == 0
        assert db.session.query(Question).filter_by(region_id="RU-MOS").count() == 1

        # Полная очистка
        deleted_all = reset_questions(None)
        assert deleted_all == 1
        assert db.session.query(Question).count() == 0
