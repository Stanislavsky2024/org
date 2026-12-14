"""Тесты Фазы В (ивент «Калининград») и Фазы Г (финал и двойной лидерборд)."""

from datetime import datetime, timezone

import pytest

from app.extensions import db, socketio
from app.game.graph import KALININGRAD_ID
from app.game.runtime import GameError
from app.models import Player, Question


def _prepare_playing_game(engine, fake_clock, seed_questions, *, team_sizes=(4, 2, 0)):
    snap = engine.create_room(
        team_count=len(team_sizes),
        max_players_per_team=5,
        scale_length=3,
        duration_minutes=20,
    )
    code = snap["code"]
    team_ids = [t["id"] for t in snap["teams"]]
    players_by_team = {tid: [] for tid in team_ids}

    for tid, count in zip(team_ids, team_sizes):
        for i in range(count):
            p, _ = engine.join_room_player(code, f"Игрок{i}", f"Ком{tid}")
            engine.select_team(code, p["id"], tid)
            players_by_team[tid].append(p["id"])

    engine.start_selection(code)
    fake_clock.advance(20)
    starts = ["RU-MOS", "RU-SVE", "RU-KAM"]
    for tid, start_rid in zip(team_ids, starts):
        for pid in players_by_team[tid]:
            engine.vote_starting_region(code, pid, start_rid)
    engine.start_game(code)

    seed_questions(["RU-TVE", "RU-MOS", "RU-SVE", KALININGRAD_ID], per_region=10)
    return code, team_ids, players_by_team


def _correct_idx(question_id: int) -> int:
    return db.session.get(Question, question_id).correct_index


def test_kaliningrad_closes_modals_without_penalty_unlimited_players_and_clamps_expires(
    engine, fake_clock, seed_questions
):
    code, team_ids, players = _prepare_playing_game(engine, fake_clock, seed_questions, team_sizes=(4, 2, 0))
    t1, t2, t3 = team_ids  # t3 пустая -> is_eliminated=True

    # Команда 1 атакует RU-TVE и делает 1 верный ответ (шкала = [t1, None, None])
    q_reg, _ = engine.enter_region(code, players[t1][0], "RU-TVE")
    res_reg, _ = engine.answer_question(
        code, players[t1][0], q_reg["attempt_id"], _correct_idx(q_reg["question"]["id"])
    )
    assert res_reg["scale_cells"] == [t1, None, None]

    game_ends_before = engine.get_room_snapshot(code)["timers"]["game_ends_at"]

    # Запускаем блиц «Калининград»
    snap_kgd = engine.start_kaliningrad(code)
    assert snap_kgd["timers"]["kaliningrad_status"] == "active"
    assert snap_kgd["timers"]["game_ends_at"] == game_ends_before  # 20-мин таймер продолжает идти!
    assert snap_kgd["kaliningrad_result"] is None  # публичный снапшот скрывает очки во время блица!

    # Открытая модалка по RU-TVE закрыта БЕЗ штрафа (шкала осталась 1/3, слоты очищены)
    assert snap_kgd["regions"]["RU-TVE"]["scale_value"] == 1
    assert snap_kgd["regions"]["RU-TVE"]["scale_team_id"] == t1
    assert snap_kgd["regions"]["RU-TVE"]["duel"]["is_active"] is False

    # Повторный запуск невозможен
    with pytest.raises(GameError) as exc:
        engine.start_kaliningrad(code)
    assert exc.value.code == "KALININGRAD_UNAVAILABLE"

    # Обычные атаки по карте приостановлены во время блица
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, players[t1][0], "RU-TVE")
    assert exc.value.code == "INVALID_PHASE"

    # Все 4 игрока команды 1 могут одновременно участвовать (нет лимита 2 чел!)
    kgd_questions = []
    for pid in players[t1]:
        q_k, score_k = engine.enter_kaliningrad(code, pid)
        assert q_k["mode"] == "kaliningrad"
        assert q_k["region_id"] == KALININGRAD_ID
        assert q_k["own_team_score"] == 0
        assert score_k == {"team_id": t1, "score": 0}
        kgd_questions.append(q_k)
    assert len({q["question"]["id"] for q in kgd_questions}) == 4  # все 4 получили разные вопросы!

    # Проверяем ограничение expires_at вопроса <= kaliningrad_ends_at:
    # промотаем время на 48 секунд (осталось 12 секунд до конца 60с блица)
    fake_clock.advance(48)
    q_late, _ = engine.enter_kaliningrad(code, players[t2][0])
    assert q_late["expires_at"] == snap_kgd["timers"]["kaliningrad_ends_at"]
    assert q_late["duration_seconds"] == 12


def test_kaliningrad_tie_break_by_last_score_at_and_permanent_lock(engine, fake_clock, seed_questions):
    code, team_ids, players = _prepare_playing_game(engine, fake_clock, seed_questions, team_sizes=(2, 2))
    t1, t2 = team_ids

    engine.start_kaliningrad(code)
    q1, _ = engine.enter_kaliningrad(code, players[t1][0])
    q2, _ = engine.enter_kaliningrad(code, players[t2][0])

    # Команда 2 набирает 2 очка РАНЬШЕ (t+5s, t+10s)
    fake_clock.advance(5)
    r2_a, _ = engine.answer_kaliningrad(code, players[t2][0], q2["attempt_id"], _correct_idx(q2["question"]["id"]))
    fake_clock.advance(5)
    q2_next = r2_a["next_question"]
    engine.answer_kaliningrad(code, players[t2][0], q2_next["attempt_id"], _correct_idx(q2_next["question"]["id"]))

    # Команда 1 набирает те же 2 очка ПОЗЖЕ (t+15s, t+20s)
    fake_clock.advance(5)
    r1_a, _ = engine.answer_kaliningrad(code, players[t1][0], q1["attempt_id"], _correct_idx(q1["question"]["id"]))
    fake_clock.advance(5)
    q1_next = r1_a["next_question"]
    engine.answer_kaliningrad(code, players[t1][0], q1_next["attempt_id"], _correct_idx(q1_next["question"]["id"]))

    ended = engine.finish_kaliningrad(code)
    assert ended is not None
    # При равенстве 2:2 побеждает команда 2, раньше набравшая 2 очка!
    assert ended["winner_team_id"] == t2
    assert ended["region"]["owner_team_id"] == t2
    assert ended["region"]["scale_value"] == 3
    assert ended["region"]["is_locked"] is True
    assert ended["scores"][0]["team_id"] == t2
    assert ended["scores"][0]["score"] == 2
    assert ended["scores"][1]["team_id"] == t1
    assert ended["scores"][1]["score"] == 2

    # В снапшоте после финиша блица появляется kaliningrad_result
    snap = engine.get_room_snapshot(code)
    assert snap["kaliningrad_result"]["winner_team_id"] == t2


def test_kaliningrad_zero_scores_leaves_neutral_and_locked(engine, fake_clock, seed_questions):
    code, team_ids, players = _prepare_playing_game(engine, fake_clock, seed_questions, team_sizes=(2, 2))

    engine.start_kaliningrad(code)
    ended = engine.finish_kaliningrad(code)
    assert ended["winner_team_id"] is None
    assert ended["region"]["owner_team_id"] is None
    assert ended["region"]["scale_value"] == 0
    assert ended["region"]["is_locked"] is True


def test_kaliningrad_team_score_is_strictly_private_to_team_room(app, engine, fake_clock, seed_questions):
    code, team_ids, players = _prepare_playing_game(engine, fake_clock, seed_questions, team_sizes=(2, 2))
    t1, t2 = team_ids

    tok_t1_p1 = db.session.get(Player, players[t1][0]).session_token
    tok_t1_p2 = db.session.get(Player, players[t1][1]).session_token
    tok_t2_p1 = db.session.get(Player, players[t2][0]).session_token

    c_t1_p1 = socketio.test_client(app)
    c_t1_p2 = socketio.test_client(app)
    c_t2_p1 = socketio.test_client(app)
    c_proj = socketio.test_client(app)

    c_t1_p1.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_t1_p1})
    c_t1_p2.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_t1_p2})
    c_t2_p1.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_t2_p1})
    c_proj.emit("room:join", {"room_code": code, "role": "projector"})

    engine.start_kaliningrad(code)
    # Сбрасываем буферы событий перед ответом
    c_t1_p1.get_received()
    c_t1_p2.get_received()
    c_t2_p1.get_received()
    c_proj.get_received()

    c_t1_p1.emit("kaliningrad:enter", {})
    rec_enter = c_t1_p1.get_received()
    q_ev = next(e for e in rec_enter if e["name"] == "kaliningrad:question")
    q_data = q_ev["args"][0]

    # Очищаем буферы
    c_t1_p2.get_received()
    c_t2_p1.get_received()
    c_proj.get_received()

    # Игрок 1 команды 1 отвечает ВЕРНО
    c_t1_p1.emit(
        "kaliningrad:answer",
        {"attempt_id": q_data["attempt_id"], "option_index": _correct_idx(q_data["question"]["id"])},
    )

    ev_t1_p1 = c_t1_p1.get_received()
    ev_t1_p2 = c_t1_p2.get_received()
    ev_t2_p1 = c_t2_p1.get_received()
    ev_proj = c_proj.get_received()

    # Сокомандники T1 получили kaliningrad:team_score
    assert any(e["name"] == "kaliningrad:team_score" and e["args"][0] == {"team_id": t1, "score": 1} for e in ev_t1_p1)
    assert any(e["name"] == "kaliningrad:team_score" and e["args"][0] == {"team_id": t1, "score": 1} for e in ev_t1_p2)

    # Команда 2 и проектор НЕ получили kaliningrad:team_score!
    assert not any(e["name"] == "kaliningrad:team_score" for e in ev_t2_p1)
    assert not any(e["name"] == "kaliningrad:team_score" for e in ev_proj)

    c_t1_p1.disconnect()
    c_t1_p2.disconnect()
    c_t2_p1.disconnect()
    c_proj.disconnect()


def test_finish_game_dual_leaderboard_percent_of_82_and_top3(engine, fake_clock, seed_questions):
    code, team_ids, players = _prepare_playing_game(engine, fake_clock, seed_questions, team_sizes=(4, 2))
    t1, t2 = team_ids

    # Зададим разные correct_answers у 4 игроков команды 1, чтобы проверить топ-3
    scores = [3, 12, 7, 9]
    for pid, sc in zip(players[t1], scores):
        db.session.get(Player, pid).correct_answers = sc
    db.session.commit()

    # Команда 1 захватывает RU-TVE -> у неё 2 региона из 82 (2.4%), у команды 2 — 1 регион (1.2%)
    q, _ = engine.enter_region(code, players[t1][0], "RU-TVE")
    for _ in range(3):
        r, _ = engine.answer_question(code, players[t1][0], q["attempt_id"], _correct_idx(q["question"]["id"]))
        q = r["next_question"]

    finished = engine.finish_game(code, reason="admin")
    assert finished["room"]["status"] == "finished"

    lb = finished["leaderboard"]
    assert lb["finished_at"].endswith("Z")
    assert len(lb["teams"]) == 2
    first = lb["teams"][0]
    second = lb["teams"][1]

    assert first["rank"] == 1
    assert first["team_id"] == t1
    assert first["regions_count"] == 2
    assert first["regions_percent"] == round(2 * 100.0 / 82, 1)  # 2.4
    # Топ-3 игрока внутри команды 1 (игрок 0 ответил +3 раза -> 6; игроки: 6, 12, 7, 9 -> топ-3: 12, 9, 7)
    assert len(first["top_players"]) == 3
    assert [p["correct_answers"] for p in first["top_players"]] == [12, 9, 7]

    assert second["rank"] == 2
    assert second["team_id"] == t2
    assert second["regions_count"] == 1
    assert second["regions_percent"] == round(1 * 100.0 / 82, 1)  # 1.2


def test_kaliningrad_wrong_answer_and_timeout_cooldown_persists_on_reenter(
    engine, fake_clock, seed_questions
):
    from datetime import timedelta

    from app.game.runtime import format_iso_utc

    code, team_ids, players = _prepare_playing_game(engine, fake_clock, seed_questions, team_sizes=(2, 2))
    t1 = team_ids[0]
    p1 = players[t1][0]
    p1_tok = db.session.get(Player, p1).session_token
    engine.authenticate_socket_join(sid="sid-kgd-cd", room_code=code, role="player", player_token=p1_tok)

    engine.start_kaliningrad(code)
    q1, _ = engine.enter_kaliningrad(code, p1)
    assert q1["cooldown_seconds"] == 0
    assert q1["cooldown_until"] is None

    # Неверный ответ в блице -> 20-секундный кулдаун
    t_wrong = fake_clock()
    expected_cd = format_iso_utc(t_wrong + timedelta(seconds=20))
    wrong_idx = (_correct_idx(q1["question"]["id"]) + 1) % 4
    res, score_payload = engine.answer_kaliningrad(code, p1, q1["attempt_id"], wrong_idx)
    assert res["is_correct"] is False
    assert score_payload is None
    assert res["cooldown_seconds"] == 20
    assert res["cooldown_until"] == expected_cd
    q2 = res["next_question"]
    assert q2 is not None
    assert q2["cooldown_until"] == expected_cd

    # Ответ через 4 секунды отклонён с ANSWER_COOLDOWN
    fake_clock.advance(4)
    with pytest.raises(GameError) as exc:
        engine.answer_kaliningrad(code, p1, q2["attempt_id"], _correct_idx(q2["question"]["id"]))
    assert exc.value.code == "ANSWER_COOLDOWN"

    # Повторный enter_kaliningrad НЕ сбрасывает кулдаун!
    q_reenter, _ = engine.enter_kaliningrad(code, p1)
    assert q_reenter["cooldown_until"] == expected_cd
    assert q_reenter["cooldown_seconds"] == 16

    # Через оставшиеся 16 секунд (t + 20s) ответ принимается и приносит +1 очко
    fake_clock.advance(16)
    res_ok, score_ok = engine.answer_kaliningrad(
        code, p1, q_reenter["attempt_id"], _correct_idx(q_reenter["question"]["id"])
    )
    assert res_ok["is_correct"] is True
    assert res_ok["cooldown_seconds"] == 0
    assert res_ok["cooldown_until"] is None
    assert score_ok == {"team_id": t1, "score": 1}


def test_player_stats_and_top3_use_only_correct_answers_never_total_answers(
    engine, fake_clock, seed_questions
):
    code, team_ids, players = _prepare_playing_game(engine, fake_clock, seed_questions, team_sizes=(4, 2))
    t1 = team_ids[0]
    p_many_wrong, p_clean_two, p_clean_one, p_zero = players[t1]

    # p_many_wrong делает 3 ошибки и 1 правильный ответ (total_answers=4, correct_answers=1)
    q, _ = engine.enter_region(code, p_many_wrong, "RU-TVE")
    for _ in range(3):
        wrong_idx = (_correct_idx(q["question"]["id"]) + 1) % 4
        r, _ = engine.answer_question(code, p_many_wrong, q["attempt_id"], wrong_idx)
        fake_clock.advance(20)
        q = r["next_question"]
    r_ok, _ = engine.answer_question(code, p_many_wrong, q["attempt_id"], _correct_idx(q["question"]["id"]))
    assert r_ok["is_correct"] is True
    engine.leave_region(code, p_many_wrong, "RU-TVE")

    # p_clean_two делает 2 правильных ответа без ошибок (total_answers=2, correct_answers=2)
    q2, _ = engine.enter_region(code, p_clean_two, "RU-TVE")
    for _ in range(2):
        r2, _ = engine.answer_question(code, p_clean_two, q2["attempt_id"], _correct_idx(q2["question"]["id"]))
        q2 = r2["next_question"]

    snap = engine.get_room_snapshot(code)
    team1_snap = next(t for t in snap["teams"] if t["id"] == t1)

    # Ни в players, ни в top_players нет поля total_answers
    for item in team1_snap["players"] + team1_snap["top_players"]:
        assert "total_answers" not in item
        assert "correct_answers" in item

    # p_clean_two (2 верных) выше p_many_wrong (1 верный при 4 всего)
    assert team1_snap["top_players"][0]["id"] == p_clean_two
    assert team1_snap["top_players"][0]["correct_answers"] == 2
    assert team1_snap["top_players"][1]["id"] == p_many_wrong
    assert team1_snap["top_players"][1]["correct_answers"] == 1

    # Проверяем и финальный лидерборд
    finished = engine.finish_game(code, reason="admin")
    lb_t1 = next(t for t in finished["leaderboard"]["teams"] if t["team_id"] == t1)
    assert lb_t1["top_players"][0]["id"] == p_clean_two
    assert lb_t1["top_players"][0]["correct_answers"] == 2
    assert lb_t1["top_players"][1]["id"] == p_many_wrong
    assert lb_t1["top_players"][1]["correct_answers"] == 1
    for item in lb_t1["top_players"]:
        assert "total_answers" not in item
