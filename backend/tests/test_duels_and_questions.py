"""Тесты Фазы Б: атаки соседей, лимиты 2x2, освобождение слотов, выбывание и неповторяемость вопросов."""

import pytest

from app.extensions import db
from app.game.graph import KALININGRAD_ID
from app.game.runtime import GameError
from app.models import Question, TeamUsedQuestion


def _start_playing_room(engine, fake_clock, seed_questions, *, scale_length=3, team_sizes=(3, 3, 2)):
    snap = engine.create_room(
        team_count=len(team_sizes),
        max_players_per_team=5,
        scale_length=scale_length,
        duration_minutes=20,
    )
    code = snap["code"]
    team_ids = [t["id"] for t in snap["teams"]]
    players_by_team = {tid: [] for tid in team_ids}

    for tid, count in zip(team_ids, team_sizes):
        for i in range(count):
            p, _ = engine.join_room_player(code, f"Игрок{i}", f"Т{tid}")
            engine.select_team(code, p["id"], tid)
            players_by_team[tid].append(p["id"])

    engine.start_selection(code)
    fake_clock.advance(20)

    # Фиксируем предсказуемые стартовые регионы (BFS >= 3 между ними):
    # T1 -> RU-MOS, T2 -> RU-VLG (соседи: RU-YAR граничит и с RU-MOS, и с RU-VLG? проверим динамически!)
    # Выбираем RU-MOS (T1), RU-KIR (T2, dist=3 от MOS? Проверим: MOS-YAR-KOS-KIR -> dist=3!), RU-SAR (T3)
    starts = ["RU-MOS", "RU-KIR", "RU-KAM"][: len(team_ids)]
    for tid, start_rid in zip(team_ids, starts):
        for pid in players_by_team[tid]:
            engine.vote_starting_region(code, pid, start_rid)

    engine.start_game(code)
    seed_questions(
        ["RU-MOS", "RU-TVE", "RU-YAR", "RU-VLA", "RU-KOS", "RU-KIR", "RU-NIZ", "RU-KAM", KALININGRAD_ID],
        per_region=6,
    )
    return code, team_ids, players_by_team


def _correct_idx(question_id: int) -> int:
    return db.session.get(Question, question_id).correct_index


def test_only_neighbors_attackable_and_question_hides_correct_index(engine, fake_clock, seed_questions):
    code, team_ids, players = _start_playing_room(engine, fake_clock, seed_questions, team_sizes=(2, 2))
    t1, t2 = team_ids
    p1 = players[t1][0]

    # Нельзя атаковать несоседний регион (RU-KAM не граничит с RU-MOS)
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, p1, "RU-KAM")
    assert exc.value.code == "REGION_FORBIDDEN"

    # Нельзя атаковать Калининград в обычной фазе
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, p1, KALININGRAD_ID)
    assert exc.value.code == "REGION_FORBIDDEN"

    # Нельзя войти в собственный неповреждённый и неатакуемый регион
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, p1, "RU-MOS")
    assert exc.value.code == "REGION_FORBIDDEN"

    # Соседний RU-TVE доступен для атаки
    q_payload, reg_payload = engine.enter_region(code, p1, "RU-TVE")
    assert q_payload["region_id"] == "RU-TVE"
    assert "correct_index" not in q_payload["question"]
    assert reg_payload["region"]["duel"]["is_active"] is True
    assert reg_payload["region"]["duel"]["slots"] == {str(t1): 1}


def test_limits_2_players_per_team_and_2_teams_per_region_and_leave_preserves_scale(
    engine, fake_clock, seed_questions
):
    code, team_ids, players = _start_playing_room(engine, fake_clock, seed_questions, team_sizes=(3, 3, 2))
    t1, t2, t3 = team_ids

    # Команда 1 (RU-MOS) входит двумя игроками в соседний RU-VLA
    q1, _ = engine.enter_region(code, players[t1][0], "RU-VLA")
    q2, reg = engine.enter_region(code, players[t1][1], "RU-VLA")
    assert q1["question"]["id"] != q2["question"]["id"]  # одновременные вопросы не повторяются!
    assert reg["region"]["duel"]["slots"] == {str(t1): 2}

    # Третий игрок команды 1 получает TEAM_SLOTS_FULL
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, players[t1][2], "RU-VLA")
    assert exc.value.code == "TEAM_SLOTS_FULL"

    # Игрок 1 отвечает верно -> шкала RU-VLA становится [t1, None, None]
    res, _ = engine.answer_question(code, players[t1][0], q1["attempt_id"], _correct_idx(q1["question"]["id"]))
    assert res["is_correct"] is True
    assert res["scale_cells"] == [t1, None, None]
    assert res["next_question"] is not None

    # Оба игрока команды 1 выходят -> дуэль завершается, промежуточная шкала сохраняется (но накладывается кулдаун 20с)!
    engine.leave_region(code, players[t1][0], "RU-VLA")
    leave_payload = engine.leave_region(code, players[t1][1], "RU-VLA")
    assert leave_payload["region"]["scale_value"] == 1
    assert leave_payload["region"]["scale_team_id"] == t1
    assert leave_payload["region"]["duel"]["is_active"] is False
    fake_clock.advance(20)

    # Теперь проверяем лимит 2 команды на занятом регионе (слот №1 закреплён за владельцем!)
    # Подтянем T2 (RU-KIR -> RU-NIZ -> граничит с RU-VLA) и T3 через захват RU-NIZ
    # Для быстроты: T1 захватывает RU-VLA (осталось 2 верных ответа), затем T2 захватывает RU-NIZ (сосед RU-KIR и RU-VLA)
    q1b, _ = engine.enter_region(code, players[t1][0], "RU-VLA")
    for _ in range(2):
        ans_res, _ = engine.answer_question(
            code, players[t1][0], q1b["attempt_id"], _correct_idx(q1b["question"]["id"])
        )
        q1b = ans_res["next_question"]
    assert engine.get_room_snapshot(code)["regions"]["RU-VLA"]["owner_team_id"] == t1

    # T2 захватывает RU-NIZ (сосед RU-KIR)
    q_t2, _ = engine.enter_region(code, players[t2][0], "RU-NIZ")
    for _ in range(3):
        ans_res, _ = engine.answer_question(
            code, players[t2][0], q_t2["attempt_id"], _correct_idx(q_t2["question"]["id"])
        )
        q_t2 = ans_res["next_question"]
    assert engine.get_room_snapshot(code)["regions"]["RU-NIZ"]["owner_team_id"] == t2

    # Даём T3 владение RU-IVA (сосед RU-VLA) напрямую через БД, чтобы проверить 2-ю атаку на занятый регион T1
    from app.models import Room, RoomRegion

    room = db.session.query(Room).filter_by(code=code).one()
    rr_iva = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-IVA").one()
    rr_iva.owner_team_id = t3
    rr_iva.scale_team_id = t3
    rr_iva.scale_value = 3
    db.session.commit()

    # T2 атакует занятый T1 регион RU-VLA (защитников 0, но слот №1 за T1!)
    _, duel_upd = engine.enter_region(code, players[t2][0], "RU-VLA")
    assert duel_upd["region"]["duel"]["is_active"] is True
    assert duel_upd["region"]["duel"]["teams"] == [t1, t2]
    assert duel_upd["region"]["duel"]["attacker_team_id"] == t2

    # T3 пытается третьей войти в занятый RU-VLA -> DUEL_TEAMS_FULL!
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, players[t3][0], "RU-VLA")
    assert exc.value.code == "DUEL_TEAMS_FULL"

    # А вот сам владелец T1 МОЖЕТ войти в защиту!
    _, def_upd = engine.enter_region(code, players[t1][0], "RU-VLA")
    assert def_upd["region"]["duel"]["slots"] == {str(t1): 1, str(t2): 1}


def test_disconnect_and_offline_timeout_auto_release_slot(engine, fake_clock, seed_questions):
    code, team_ids, players = _start_playing_room(engine, fake_clock, seed_questions, team_sizes=(3, 2))
    t1 = team_ids[0]
    p1, p2, p3 = players[t1]

    # Регистрируем сокеты для p1 и p2
    from app.models import Player

    tok1 = db.session.get(Player, p1).session_token
    tok2 = db.session.get(Player, p2).session_token
    engine.authenticate_socket_join(sid="sid-1", room_code=code, role="player", player_token=tok1)
    engine.authenticate_socket_join(sid="sid-2", room_code=code, role="player", player_token=tok2)

    q1, _ = engine.enter_region(code, p1, "RU-TVE")
    engine.enter_region(code, p2, "RU-TVE")

    # p3 не может войти (2/2 занято)
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, p3, "RU-TVE")
    assert exc.value.code == "TEAM_SLOTS_FULL"

    # Обрыв связи p1 -> слот автоматически освобождается без штрафа!
    engine.handle_socket_disconnect("sid-1")
    snap = engine.get_room_snapshot(code)
    assert snap["regions"]["RU-TVE"]["duel"]["slots"] == {str(t1): 1}

    # Теперь p3 (без сокета = оффлайн) может войти и ответить верно (+1)
    q3, _ = engine.enter_region(code, p3, "RU-TVE")
    ans3, _ = engine.answer_question(code, p3, q3["attempt_id"], _correct_idx(q3["question"]["id"]))
    assert ans3["scale_cells"] == [t1, None, None]
    next_attempt_id = ans3["next_question"]["attempt_id"]

    # Срабатывает 30с таймаут у оффлайн-игрока p3 вне дуэли -> шкала не меняется И слот автоматически освобождён!
    timeout_res = engine.handle_question_timeout(code, next_attempt_id)
    assert timeout_res["reason"] == "timeout"
    assert timeout_res["is_correct"] is False
    assert timeout_res["scale_cells"] == [t1, None, None]
    assert timeout_res["battle_ended"] is True
    assert timeout_res["battle_end_reason"] == "disconnected"
    assert timeout_res["next_question"] is None

    snap_after = engine.get_room_snapshot(code)
    assert snap_after["regions"]["RU-TVE"]["duel"]["slots"] == {str(t1): 1}  # остался только онлайн p2


def test_elimination_at_zero_regions_and_soft_question_pool_reset(engine, fake_clock, seed_questions):
    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=1, team_sizes=(2, 2)
    )
    t1, t2 = team_ids
    p1 = players[t1][0]
    p2 = players[t2][0]

    # Сделаем RU-TVE единственным регионом команды 2 (заменив RU-KIR), чтобы T1 (RU-MOS) граничила с T2!
    from app.models import Room, RoomRegion

    room = db.session.query(Room).filter_by(code=code).one()
    rr_kir = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-KIR").one()
    rr_kir.owner_team_id = None
    rr_kir.scale_team_id = None
    rr_kir.scale_value = 0
    rr_tve = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-TVE").one()
    rr_tve.owner_team_id = t2
    rr_tve.scale_team_id = t2
    rr_tve.scale_value = 1
    db.session.commit()

    # T1 атакует RU-TVE (L=1: 1 верный ответ сбивает до 0, 2-й захватывает и выбивает T2!)
    q, _ = engine.enter_region(code, p1, "RU-TVE")
    res1, upd1 = engine.answer_question(code, p1, q["attempt_id"], _correct_idx(q["question"]["id"]))
    assert upd1["captured"] is False
    assert res1["next_question"] is not None

    q2 = res1["next_question"]
    res2, upd2 = engine.answer_question(code, p1, q2["attempt_id"], _correct_idx(q2["question"]["id"]))
    assert upd2["captured"] is True
    assert upd2["captured_by_team_id"] == t1
    assert upd2["eliminated_team_id"] == t2
    assert res2["battle_ended"] is True
    assert res2["battle_end_reason"] == "captured"

    # Выбывшая команда 2 больше не может входить в регионы
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, p2, "RU-MOS")
    assert exc.value.code == "FORBIDDEN"

    # Проверяем неповторяемость вопросов и мягкий сброс ТОЛЬКО для пары (t1, RU-YAR)
    # В RU-YAR 6 вопросов; в RU-TVE уже использовано 2 вопроса командой t1
    used_tve_before = (
        db.session.query(TeamUsedQuestion)
        .join(Question, Question.id == TeamUsedQuestion.question_id)
        .filter(TeamUsedQuestion.team_id == t1, Question.region_id == "RU-TVE")
        .count()
    )
    assert used_tve_before == 2

    # Команда t1 отвечает неправильно на все 6 вопросов RU-YAR (чтобы не захватить при L=1),
    # собирая 6 уникальных question_id, а 7-й вызывает мягкий сброс для (t1, RU-YAR)!
    q_yar, _ = engine.enter_region(code, p1, "RU-YAR")
    seen_ids = []
    for _ in range(6):
        qid = q_yar["question"]["id"]
        seen_ids.append(qid)
        wrong_idx = (_correct_idx(qid) + 1) % 4
        r, _ = engine.answer_question(code, p1, q_yar["attempt_id"], wrong_idx)
        assert r["cooldown_seconds"] == 20
        assert r["cooldown_until"] is not None
        fake_clock.advance(20)
        q_yar = r["next_question"]

    assert len(set(seen_ids)) == 6  # все 6 уникальны!
    # 7-й вопрос выдан после мягкого сброса истории (t1, RU-YAR)
    assert q_yar is not None
    assert q_yar["question"]["id"] in set(seen_ids)

    # При этом история (t1, RU-TVE) НЕ затронута!
    used_tve_after = (
        db.session.query(TeamUsedQuestion)
        .join(Question, Question.id == TeamUsedQuestion.question_id)
        .filter(TeamUsedQuestion.team_id == t1, Question.region_id == "RU-TVE")
        .count()
    )
    assert used_tve_after == 2


def test_solo_owner_restoration_via_engine_closes_modal_when_full(engine, fake_clock, seed_questions):
    code, team_ids, players = _start_playing_room(engine, fake_clock, seed_questions, scale_length=3, team_sizes=(2, 2))
    t1, t2 = team_ids
    p1 = players[t1][0]

    # Повредим собственный регион команды 1 (RU-MOS): 1/3 без активного захватчика
    from app.models import Room, RoomRegion

    room = db.session.query(Room).filter_by(code=code).one()
    rr_mos = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-MOS").one()
    rr_mos.scale_team_id = t1
    rr_mos.scale_value = 1
    db.session.commit()

    # Владелец может войти в повреждённый регион и восстановить шкалу
    q1, _ = engine.enter_region(code, p1, "RU-MOS")
    # Ошибка в одиночном восстановлении (вне дуэли): шкала не меняется [t1, None, None] (+ 20с кулдаун)
    r_wrong, _ = engine.answer_question(code, p1, q1["attempt_id"], (_correct_idx(q1["question"]["id"]) + 1) % 4)
    assert r_wrong["scale_cells"] == [t1, None, None]
    assert r_wrong["battle_ended"] is False
    assert r_wrong["cooldown_seconds"] == 20
    fake_clock.advance(20)

    # 2 верных ответа: 1 -> 2 -> 3 (полностью восстановлено, модалка закрывается!)
    cur_q = r_wrong["next_question"]
    for step in range(2, 4):
        r, upd = engine.answer_question(code, p1, cur_q["attempt_id"], _correct_idx(cur_q["question"]["id"]))
        assert r["scale_cells"] == [t1] * step + [None] * (3 - step)
        assert upd["captured"] is False  # владелец не менялся
        cur_q = r["next_question"]
    assert r["battle_ended"] is True
    assert r["battle_end_reason"] == "captured"
    assert cur_q is None


def test_wrong_answer_and_timeout_cooldown_persists_across_reopen_and_region_switch(
    engine, fake_clock, seed_questions
):
    from datetime import timedelta

    from app.game.runtime import format_iso_utc
    from app.models import Player

    code, team_ids, players = _start_playing_room(engine, fake_clock, seed_questions, scale_length=3, team_sizes=(2, 2))
    t1 = team_ids[0]
    p1 = players[t1][0]
    p1_tok = db.session.get(Player, p1).session_token
    engine.authenticate_socket_join(sid="sid-cd-1", room_code=code, role="player", player_token=p1_tok)

    # 1. Вход в RU-TVE и неверный ответ -> кулдаун ровно 20с, таймер следующего вопроса отложен на +20с
    q1, _ = engine.enter_region(code, p1, "RU-TVE")
    t_wrong = fake_clock()
    expected_cd_until = format_iso_utc(t_wrong + timedelta(seconds=20))
    expected_next_expires = format_iso_utc(t_wrong + timedelta(seconds=50))

    wrong_idx = (_correct_idx(q1["question"]["id"]) + 1) % 4
    res, _ = engine.answer_question(code, p1, q1["attempt_id"], wrong_idx)
    assert res["is_correct"] is False
    assert res["cooldown_seconds"] == 20
    assert res["cooldown_until"] == expected_cd_until
    q_next = res["next_question"]
    assert q_next is not None
    assert q_next["cooldown_seconds"] == 20
    assert q_next["cooldown_until"] == expected_cd_until
    assert q_next["expires_at"] == expected_next_expires

    # 2. Попытка ответить через 3 секунды отклоняется с ANSWER_COOLDOWN без потери попытки
    fake_clock.advance(3)
    with pytest.raises(GameError) as exc:
        engine.answer_question(code, p1, q_next["attempt_id"], _correct_idx(q_next["question"]["id"]))
    assert exc.value.code == "ANSWER_COOLDOWN"

    # /me также возвращает активный кулдаун
    me = engine.get_player_me(code, p1_tok)
    assert me["cooldown_until"] == expected_cd_until
    assert me["cooldown_seconds"] == 17

    # 3. Закрытие и повторное открытие того же региона НЕ сбрасывает кулдаун!
    engine.leave_region(code, p1, "RU-TVE")
    fake_clock.advance(1)  # t + 4s (осталось 16с)
    q_reopen, _ = engine.enter_region(code, p1, "RU-TVE")
    assert q_reopen["cooldown_until"] == expected_cd_until
    assert q_reopen["cooldown_seconds"] == 16
    with pytest.raises(GameError) as exc:
        engine.answer_question(code, p1, q_reopen["attempt_id"], _correct_idx(q_reopen["question"]["id"]))
    assert exc.value.code == "ANSWER_COOLDOWN"

    # 4. Переход на ДРУГОЙ соседний регион (RU-YAR) тоже НЕ сбрасывает кулдаун!
    fake_clock.advance(1)  # t + 5s (осталось 15с)
    q_other, _ = engine.enter_region(code, p1, "RU-YAR")
    assert q_other["cooldown_until"] == expected_cd_until
    assert q_other["cooldown_seconds"] == 15
    assert q_other["expires_at"] == expected_next_expires
    with pytest.raises(GameError) as exc:
        engine.answer_question(code, p1, q_other["attempt_id"], _correct_idx(q_other["question"]["id"]))
    assert exc.value.code == "ANSWER_COOLDOWN"

    # Даже через 19 секунд ответ всё ещё блокируется
    fake_clock.advance(14)  # t + 19s (осталась 1с)
    with pytest.raises(GameError) as exc:
        engine.answer_question(code, p1, q_other["attempt_id"], _correct_idx(q_other["question"]["id"]))
    assert exc.value.code == "ANSWER_COOLDOWN"

    # 5. Через оставшуюся 1 секунду (t + 20s) кулдаун истёк — верный ответ проходит!
    fake_clock.advance(1)
    ok_res, _ = engine.answer_question(code, p1, q_other["attempt_id"], _correct_idx(q_other["question"]["id"]))
    assert ok_res["is_correct"] is True
    assert ok_res["cooldown_seconds"] == 0
    assert ok_res["cooldown_until"] is None
    assert ok_res["scale_cells"] == [t1, None, None]

    # 6. Истечение 30-секундного таймера тоже включает 20-секундный кулдаун!
    q_to_timeout = ok_res["next_question"]
    fake_clock.advance(30)
    t_timeout = fake_clock()
    timeout_res = engine.handle_question_timeout(code, q_to_timeout["attempt_id"])
    assert timeout_res["reason"] == "timeout"
    assert timeout_res["is_correct"] is False
    assert timeout_res["cooldown_seconds"] == 20
    assert timeout_res["cooldown_until"] == format_iso_utc(t_timeout + timedelta(seconds=20))
    q_after_to = timeout_res["next_question"]
    assert q_after_to is not None
    assert q_after_to["cooldown_until"] == timeout_res["cooldown_until"]

    # Сразу после таймаута ответить нельзя
    with pytest.raises(GameError) as exc:
        engine.answer_question(code, p1, q_after_to["attempt_id"], _correct_idx(q_after_to["question"]["id"]))
    assert exc.value.code == "ANSWER_COOLDOWN"

    fake_clock.advance(20)
    ok_after_to, _ = engine.answer_question(code, p1, q_after_to["attempt_id"], _correct_idx(q_after_to["question"]["id"]))
    assert ok_after_to["is_correct"] is True


def test_full_enemy_region_capture_scale_progression_and_elimination_l3(
    app, engine, fake_clock, seed_questions
):
    """Интеграционный тест полного отъёма соседнего вражеского региона (L=3) до смены владельца и выбывания."""
    from app.extensions import socketio
    from app.models import Player, Room, RoomRegion

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(2, 2)
    )
    team_k, team_z = team_ids
    pk = players[team_k][0]
    pz = players[team_z][0]

    # Делаем RU-TVE (сосед RU-MOS команды K) единственным регионом команды Z со шкалой [Z, Z, Z]
    room = db.session.query(Room).filter_by(code=code).one()
    rr_kir = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-KIR").one()
    rr_kir.owner_team_id = None
    rr_kir.scale_team_id = None
    rr_kir.scale_value = 0

    rr_tve = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-TVE").one()
    rr_tve.owner_team_id = team_z
    rr_tve.scale_team_id = team_z
    rr_tve.scale_value = 3
    db.session.commit()

    # 1. Граф возвращает вражеский соседний регион RU-TVE среди доступных целей команды K
    assert "RU-TVE" in engine.graph.attackable_regions(["RU-MOS"])

    # Подключаем защитника Z по сокету, чтобы проверить уведомление о потере региона
    tok_z = db.session.get(Player, pz).session_token
    c_z = socketio.test_client(app)
    c_z.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_z})
    c_z.get_received()

    # 2. Команда K атакует вражеский RU-TVE, защитник Z тоже входит в защиту
    q_k, upd_enter = engine.enter_region(code, pk, "RU-TVE")
    assert upd_enter["region"]["owner_team_id"] == team_z
    assert upd_enter["region"]["duel"]["is_active"] is True
    assert upd_enter["region"]["duel"]["teams"] == [team_z, team_k]
    assert upd_enter["region"]["duel"]["attacker_team_id"] == team_k

    c_z.emit("region:enter", {"region_id": "RU-TVE"})
    c_z.get_received()

    # 3. Проходим всю шкалу L=3: [Z,Z,Z] -> [Z,Z,0] -> [Z,0,0] -> [0,0,0] -> [K,0,0] -> [K,K,0] -> [K,K,K]
    expected_steps = [
        ([team_z, team_z, None], team_z, False),
        ([team_z, None, None], team_z, False),
        ([None, None, None], team_z, False),
        ([team_k, None, None], team_z, False),
        ([team_k, team_k, None], team_z, False),
        ([team_k, team_k, team_k], team_k, True),
    ]

    cur_q = q_k
    last_res = None
    last_upd = None
    for expected_cells, expected_owner, expected_captured in expected_steps:
        last_res, last_upd = engine.answer_question(
            code, pk, cur_q["attempt_id"], _correct_idx(cur_q["question"]["id"])
        )
        assert last_res["is_correct"] is True
        assert last_res["scale_cells"] == expected_cells
        assert last_res["owner_team_id"] == expected_owner
        assert last_upd["captured"] is expected_captured
        cur_q = last_res["next_question"]

    # 4. Проверяем смену владельца, счётчики территорий и выбывание команды Z (0 регионов)
    assert last_res["battle_ended"] is True
    assert last_res["battle_end_reason"] == "captured"
    assert last_upd["captured_by_team_id"] == team_k
    assert last_upd["eliminated_team_id"] == team_z
    assert cur_q is None

    teams_by_id = {t["id"]: t for t in last_upd["teams"]}
    assert teams_by_id[team_k]["regions_count"] == 2
    assert teams_by_id[team_k]["is_eliminated"] is False
    assert teams_by_id[team_z]["regions_count"] == 0
    assert teams_by_id[team_z]["is_eliminated"] is True

    # Защитник Z получил уведомление о проигрыше битвы
    z_evs = c_z.get_received()
    assert any(
        e["name"] == "question:result"
        and e["args"][0]["battle_ended"] is True
        and e["args"][0]["battle_end_reason"] == "lost"
        for e in z_evs
    )

    # Выбывшая команда Z больше не может атаковать
    with pytest.raises(GameError) as exc:
        engine.enter_region(code, pz, "RU-MOS")
    assert exc.value.code == "FORBIDDEN"

    c_z.disconnect()


def test_questions_non_repeating_only_within_own_team(engine, fake_clock, seed_questions):
    """Вопросы не повторяются внутри своей команды, но другая команда получает независимый пул."""
    from app.models import Room, RoomRegion

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(2, 2)
    )
    t1, t2 = team_ids
    p1 = players[t1][0]
    p2 = players[t2][0]

    # Сделаем RU-YAR общим соседом для T1 (RU-MOS) и T2 (дадим T2 соседний RU-KOS)
    room = db.session.query(Room).filter_by(code=code).one()
    rr_kos = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-KOS").one()
    rr_kos.owner_team_id = t2
    rr_kos.scale_team_id = t2
    rr_kos.scale_value = 3
    db.session.commit()

    # T1 забирает все 6 уникальных вопросов RU-YAR (ошибаясь, чтобы не захватить)
    q1, _ = engine.enter_region(code, p1, "RU-YAR")
    t1_seen: list[int] = []
    for _ in range(6):
        qid = q1["question"]["id"]
        t1_seen.append(qid)
        wrong_idx = (_correct_idx(qid) + 1) % 4
        r, _ = engine.answer_question(code, p1, q1["attempt_id"], wrong_idx)
        fake_clock.advance(20)
        q1 = r["next_question"]
    assert len(set(t1_seen)) == 6
    engine.leave_region(code, p1, "RU-YAR")

    # T2 входит в тот же RU-YAR и тоже получает все 6 уникальных вопросов (те же ID доступны для T2!)
    q2, _ = engine.enter_region(code, p2, "RU-YAR")
    t2_seen: list[int] = []
    for _ in range(6):
        qid = q2["question"]["id"]
        t2_seen.append(qid)
        wrong_idx = (_correct_idx(qid) + 1) % 4
        r, _ = engine.answer_question(code, p2, q2["attempt_id"], wrong_idx)
        fake_clock.advance(20)
        q2 = r["next_question"]
    assert len(set(t2_seen)) == 6
    assert set(t2_seen) == set(t1_seen)


def test_leave_region_applies_cooldown_without_changing_scale_progress(
    app, engine, fake_clock, seed_questions
):
    """Добровольный выход из вопроса накладывает 20-секундный кулдаун, не изменяя шкалу контроля."""
    from datetime import timedelta

    from app.extensions import socketio
    from app.game.runtime import format_iso_utc
    from app.models import Player

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(2, 2)
    )
    t1 = team_ids[0]
    p1 = players[t1][0]
    tok1 = db.session.get(Player, p1).session_token

    c1 = socketio.test_client(app)
    c1.emit("room:join", {"room_code": code, "role": "player", "player_token": tok1})
    c1.get_received()

    # Входим в RU-TVE и даём 1 верный ответ -> шкала [t1, None, None], открыт новый вопрос
    q1, _ = engine.enter_region(code, p1, "RU-TVE")
    res1, _ = engine.answer_question(code, p1, q1["attempt_id"], _correct_idx(q1["question"]["id"]))
    assert res1["scale_cells"] == [t1, None, None]
    c1.get_received()

    # Выходим из открытого вопроса -> прогресс шкалы НЕ меняется, но накладывается 20с кулдаун!
    t_leave = fake_clock()
    expected_cd = format_iso_utc(t_leave + timedelta(seconds=20))
    c1.emit("region:leave", {"region_id": "RU-TVE"})
    evs = c1.get_received()

    left_ev = next(e for e in evs if e["name"] == "region:left")["args"][0]
    assert left_ev["region_id"] == "RU-TVE"
    assert left_ev["cooldown_seconds"] == 20
    assert left_ev["cooldown_until"] == expected_cd

    upd_ev = next(e for e in evs if e["name"] == "region:updated")["args"][0]
    assert upd_ev["region"]["scale_cells"] == [t1, None, None]
    assert upd_ev["region"]["scale_value"] == 1

    # Повторный вход через 5с всё ещё под кулдауном (осталось 15с), ответ блокируется
    fake_clock.advance(5)
    q_again, _ = engine.enter_region(code, p1, "RU-TVE")
    assert q_again["cooldown_until"] == expected_cd
    assert q_again["cooldown_seconds"] == 15
    with pytest.raises(GameError) as exc:
        engine.answer_question(code, p1, q_again["attempt_id"], _correct_idx(q_again["question"]["id"]))
    assert exc.value.code == "ANSWER_COOLDOWN"

    # Через оставшиеся 15с (итого 20с) ответ принимается, шкала растёт с 1 до 2!
    fake_clock.advance(15)
    res2, _ = engine.answer_question(code, p1, q_again["attempt_id"], _correct_idx(q_again["question"]["id"]))
    assert res2["is_correct"] is True
    assert res2["scale_cells"] == [t1, t1, None]

    c1.disconnect()


def test_leave_own_region_has_no_penalty_while_neutral_and_enemy_keep_cooldown(
    app, engine, fake_clock, seed_questions
):
    """Выход из своего региона не накладывает штраф/кулдаун; из нейтрального/чужого — 20с кулдаун."""
    from app.extensions import socketio
    from app.models import Player, Room, RoomRegion

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(2, 2)
    )
    t1, t2 = team_ids
    p1 = players[t1][0]
    tok1 = db.session.get(Player, p1).session_token

    # Повредим свой регион RU-MOS (1/3) и сделаем соседний RU-YAR вражеским (owner=t2)
    room = db.session.query(Room).filter_by(code=code).one()
    rr_mos = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-MOS").one()
    rr_mos.scale_team_id = t1
    rr_mos.scale_value = 1

    rr_yar = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-YAR").one()
    rr_yar.owner_team_id = t2
    rr_yar.scale_team_id = t2
    rr_yar.scale_value = 3
    db.session.commit()

    c1 = socketio.test_client(app)
    c1.emit("room:join", {"room_code": code, "role": "player", "player_token": tok1})
    c1.get_received()

    # 1. Вход в СВОЙ регион RU-MOS и досрочный выход -> БЕЗ штрафа и БЕЗ кулдауна!
    engine.enter_region(code, p1, "RU-MOS")
    c1.get_received()
    c1.emit("region:leave", {"region_id": "RU-MOS"})
    evs_own = c1.get_received()
    left_own = next(e for e in evs_own if e["name"] == "region:left")["args"][0]
    assert left_own["cooldown_seconds"] == 0
    assert left_own["cooldown_until"] is None

    # Сразу можно войти в соседний вражеский RU-YAR и ответить без ожидания
    q_enemy, _ = engine.enter_region(code, p1, "RU-YAR")
    assert q_enemy["cooldown_seconds"] == 0
    assert q_enemy["cooldown_until"] is None

    # 2. Досрочный выход из ЧУЖОГО региона RU-YAR -> 20с кулдаун (шкала не меняется)
    c1.get_received()
    c1.emit("region:leave", {"region_id": "RU-YAR"})
    evs_enemy = c1.get_received()
    left_enemy = next(e for e in evs_enemy if e["name"] == "region:left")["args"][0]
    assert left_enemy["cooldown_seconds"] == 20
    assert left_enemy["cooldown_until"] is not None

    c1.disconnect()


def test_wrong_answer_outside_duel_does_not_change_scale_but_inside_duel_favors_opponent(
    engine, fake_clock, seed_questions
):
    """Ошибка вне активной дуэли (нейтральный и чужой без защитника) не меняет шкалу; в дуэли — даёт очко сопернику."""
    from app.models import Room, RoomRegion

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(2, 2)
    )
    t_k, t_z = team_ids
    pk = players[t_k][0]
    pz = players[t_z][0]

    # Сделаем RU-YAR вражеским регионом команды Z со шкалой [Z, Z, None] (повреждена, защитников 0)
    room = db.session.query(Room).filter_by(code=code).one()
    rr_yar = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-YAR").one()
    rr_yar.owner_team_id = t_z
    rr_yar.scale_team_id = t_z
    rr_yar.scale_value = 2
    db.session.commit()

    # 1. Нейтральный регион RU-TVE без соперников: +1, затем ошибка -> шкала НЕ меняется!
    q_n, _ = engine.enter_region(code, pk, "RU-TVE")
    r_n1, _ = engine.answer_question(code, pk, q_n["attempt_id"], _correct_idx(q_n["question"]["id"]))
    assert r_n1["scale_cells"] == [t_k, None, None]

    q_n2 = r_n1["next_question"]
    r_n_wrong, _ = engine.answer_question(
        code, pk, q_n2["attempt_id"], (_correct_idx(q_n2["question"]["id"]) + 1) % 4
    )
    assert r_n_wrong["is_correct"] is False
    assert r_n_wrong["scale_cells"] == [t_k, None, None]  # изменение = 0!
    engine.leave_region(code, pk, "RU-TVE")
    fake_clock.advance(20)

    # 2. Атака чужого RU-YAR (owner=Z, шкала [Z, Z, None]), но защитников Z в регионе НЕТ (0 игроков)
    q_e1, _ = engine.enter_region(code, pk, "RU-YAR")
    r_e_wrong, _ = engine.answer_question(
        code, pk, q_e1["attempt_id"], (_correct_idx(q_e1["question"]["id"]) + 1) % 4
    )
    assert r_e_wrong["is_correct"] is False
    assert r_e_wrong["scale_cells"] == [t_z, t_z, None]  # Z НЕ получил очко, шкала не изменилась!
    fake_clock.advance(20)

    # 3. Теперь защитник Z входит в RU-YAR -> начинается активная дуэль игроков K vs Z!
    q_z1, _ = engine.enter_region(code, pz, "RU-YAR")

    # Ошибка атакующего K в дуэли -> сдвиг в пользу Z ([Z, Z, None] -> [Z, Z, Z])
    q_e2 = r_e_wrong["next_question"]
    r_duel_k_wrong, _ = engine.answer_question(
        code, pk, q_e2["attempt_id"], (_correct_idx(q_e2["question"]["id"]) + 1) % 4
    )
    assert r_duel_k_wrong["is_correct"] is False
    assert r_duel_k_wrong["scale_cells"] == [t_z, t_z, t_z]

    # Ошибка защитника Z в дуэли -> сдвиг в пользу K ([Z, Z, Z] -> [Z, Z, None])
    r_duel_z_wrong, _ = engine.answer_question(
        code, pz, q_z1["attempt_id"], (_correct_idx(q_z1["question"]["id"]) + 1) % 4
    )
    assert r_duel_z_wrong["is_correct"] is False
    assert r_duel_z_wrong["scale_cells"] == [t_z, t_z, None]


def test_forfeit_question_on_leave_page_respects_duel_rule_and_idempotency(
    app, engine, fake_clock, seed_questions
):
    """forfeit_question засчитывает активный вопрос как неверный (дуэль / вне дуэли) и идемпотентен."""
    from app.extensions import socketio
    from app.models import Player, Room, RoomRegion

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(1, 1)
    )
    t_k, t_z = team_ids[0], team_ids[1]
    pk, pz = players[t_k][0], players[t_z][0]
    tok_k = db.session.get(Player, pk).session_token
    tok_z = db.session.get(Player, pz).session_token

    # Задаём RU-YAR (сосед RU-MOS и RU-KOS) во владение Z с повреждённой шкалой [Z, Z, None]
    room = db.session.query(Room).filter_by(code=code).one()
    rr_yar = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-YAR").one()
    rr_yar.owner_team_id = t_z
    rr_yar.scale_team_id = t_z
    rr_yar.scale_value = 2
    db.session.commit()

    ck = socketio.test_client(app)
    cz = socketio.test_client(app)
    ck.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_k})
    cz.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_z})
    ck.get_received()
    cz.get_received()

    # 1. Вне дуэли (K атакует RU-YAR один): уход со страницы -> неверный ответ, но шкала НЕ меняется!
    q1, _ = engine.enter_region(code, pk, "RU-YAR")
    ck.get_received()

    ck.emit(
        "forfeit_question",
        {
            "attempt_id": q1["attempt_id"],
            "question_id": q1["question"]["id"],
            "reason": "left_page",
        },
    )
    evs = ck.get_received()
    res_ev = next(e for e in evs if e["name"] == "question:result")["args"][0]
    assert res_ev["attempt_id"] == q1["attempt_id"]
    assert res_ev["is_correct"] is False
    assert res_ev["forfeited"] is True
    assert res_ev["reason"] == "left_page"
    assert res_ev["cooldown_seconds"] == 20
    assert res_ev["scale_cells"] == [t_z, t_z, None]  # вне дуэли шкала не изменилась
    assert res_ev["next_question"] is not None
    q2 = res_ev["next_question"]

    total_after_first = db.session.get(Player, pk).total_answers

    # 2. Повторный forfeit для того же attempt_id -> безопасно игнорируется (нет двойного штрафа)
    dup_res = engine.forfeit_question(
        code, pk, attempt_id=q1["attempt_id"], question_id=q1["question"]["id"]
    )
    assert dup_res is None
    assert db.session.get(Player, pk).total_answers == total_after_first

    # 3. Forfeit во время активного кулдауна (для нового q2) -> безопасно игнорируется
    cd_res = engine.forfeit_question(
        code, pk, attempt_id=q2["attempt_id"], question_id=q2["question"]["id"]
    )
    assert cd_res is None
    assert db.session.get(Player, pk).total_answers == total_after_first

    # 4. Завершаем кулдаун и отвечаем верно на q2 -> forfeit для уже отвеченного q2 игнорируется
    fake_clock.advance(20)
    r_ok, _ = engine.answer_question(code, pk, q2["attempt_id"], _correct_idx(q2["question"]["id"]))
    assert r_ok["is_correct"] is True
    assert r_ok["forfeited"] is False
    assert r_ok["scale_cells"] == [t_z, None, None]  # [Z, Z, 0] -> [Z, 0, 0]
    q3 = r_ok["next_question"]

    after_answer_total = db.session.get(Player, pk).total_answers
    already_answered = engine.forfeit_question(
        code, pk, attempt_id=q2["attempt_id"], question_id=q2["question"]["id"]
    )
    assert already_answered is None
    assert db.session.get(Player, pk).total_answers == after_answer_total

    # 5. Защитник Z входит в RU-YAR -> активная дуэль! Forfeit у K сдвигает шкалу в пользу Z!
    engine.enter_region(code, pz, "RU-YAR")
    ck.get_received()

    ck.emit(
        "forfeit_question",
        {
            "attempt_id": q3["attempt_id"],
            "question_id": q3["question"]["id"],
            "reason": "left_page",
        },
    )
    evs_duel = ck.get_received()
    duel_res = next(e for e in evs_duel if e["name"] == "question:result")["args"][0]
    assert duel_res["is_correct"] is False
    assert duel_res["forfeited"] is True
    assert duel_res["reason"] == "left_page"
    assert duel_res["scale_cells"] == [t_z, t_z, None]  # в дуэли ошибка пошла в пользу Z!

    ck.disconnect()
    cz.disconnect()


def test_forfeit_question_in_kaliningrad_blitz_is_idempotent(
    app, engine, fake_clock, seed_questions
):
    """forfeit_question в блице «Калининград» засчитывает неверный ответ с кулдауном 10с и идемпотентен."""
    from app.extensions import socketio
    from app.models import Player

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(1, 1)
    )
    t1 = team_ids[0]
    p1 = players[t1][0]
    tok1 = db.session.get(Player, p1).session_token

    engine.start_kaliningrad(code)

    c1 = socketio.test_client(app)
    c1.emit("room:join", {"room_code": code, "role": "player", "player_token": tok1})
    c1.get_received()

    q_kgd, _ = engine.enter_kaliningrad(code, p1)
    c1.get_received()

    c1.emit(
        "forfeit_question",
        {
            "attempt_id": q_kgd["attempt_id"],
            "question_id": q_kgd["question"]["id"],
            "reason": "left_page",
        },
    )
    evs = c1.get_received()
    kgd_res = next(e for e in evs if e["name"] == "kaliningrad:result")["args"][0]
    assert kgd_res["attempt_id"] == q_kgd["attempt_id"]
    assert kgd_res["is_correct"] is False
    assert kgd_res["forfeited"] is True
    assert kgd_res["reason"] == "left_page"
    assert kgd_res["cooldown_seconds"] == 10
    assert kgd_res["own_team_score"] == 0
    assert kgd_res["next_question"] is not None

    # Повторный forfeit для того же attempt_id игнорируется
    assert (
        engine.forfeit_question(
            code, p1, attempt_id=q_kgd["attempt_id"], question_id=q_kgd["question"]["id"]
        )
        is None
    )

    c1.disconnect()


def test_border_loss_evicts_attacker_without_penalty_and_keeps_scale(
    app, engine, fake_clock, seed_questions
):
    """Потеря единственного граничащего региона выводит атакующего на карту без штрафа, шкала не меняется."""
    from app.extensions import socketio
    from app.models import Player, Room, RoomRegion, Team

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(1, 1)
    )
    t_k, t_z = team_ids[0], team_ids[1]
    pk, pz = players[t_k][0], players[t_z][0]
    tok_k = db.session.get(Player, pk).session_token
    tok_z = db.session.get(Player, pz).session_token

    # K владеет RU-MOS (единственная граница к RU-TVE) и RU-TUL (не граничит с RU-TVE, чтобы K не выбыла).
    # Z владеет RU-KOS и RU-VLA (граничит с RU-MOS), RU-MOS почти захвачен Z ([Z, Z, None]).
    assert "RU-MOS" in engine.graph.neighbors("RU-TVE")
    assert "RU-TUL" not in engine.graph.neighbors("RU-TVE")
    assert "RU-MOS" in engine.graph.neighbors("RU-VLA")

    room = db.session.query(Room).filter_by(code=code).one()
    rr_tul = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-TUL").one()
    rr_tul.owner_team_id = t_k
    rr_tul.scale_team_id = t_k
    rr_tul.scale_value = 3

    rr_vla = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-VLA").one()
    rr_vla.owner_team_id = t_z
    rr_vla.scale_team_id = t_z
    rr_vla.scale_value = 3

    rr_mos = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-MOS").one()
    rr_mos.scale_team_id = t_z
    rr_mos.scale_value = 2
    db.session.commit()

    ck = socketio.test_client(app)
    cz = socketio.test_client(app)
    ck.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_k})
    cz.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_z})
    ck.get_received()
    cz.get_received()

    # Игрок K заходит в RU-TVE и набивает 1 очко шкалы ([t_k, None, None])
    q_tve, _ = engine.enter_region(code, pk, "RU-TVE")
    res_tve, _ = engine.answer_question(
        code, pk, q_tve["attempt_id"], _correct_idx(q_tve["question"]["id"])
    )
    assert res_tve["scale_cells"] == [t_k, None, None]
    ck.get_received()

    # Игрок Z захватывает RU-MOS (последний ответ)
    q_mos, _ = engine.enter_region(code, pz, "RU-MOS")
    res_mos, _ = engine.answer_question(
        code, pz, q_mos["attempt_id"], _correct_idx(q_mos["question"]["id"])
    )
    assert res_mos["owner_team_id"] == t_z
    assert db.session.get(Team, t_k).is_eliminated is False

    # Игрок K получил region_access_lost, выведен из RU-TVE без штрафа и без кулдауна
    evs_k = ck.get_received()
    lost_ev = next(e for e in evs_k if e["name"] == "region_access_lost")["args"][0]
    assert lost_ev["region_id"] == "RU-TVE"
    assert lost_ev["reason"] == "border_lost"
    assert "без штрафа" in lost_ev["message"]

    runtime = engine.registry.get_room(code)
    assert pk not in runtime.active_attempts
    assert runtime.get_active_cooldown(pk, fake_clock()) is None
    assert runtime.get_battle("RU-TVE").has_player(t_k, pk) is False

    # Шкала контроля RU-TVE осталась нетронутой ([t_k, None, None])
    rr_tve = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-TVE").one()
    assert rr_tve.owner_team_id is None
    assert rr_tve.scale_team_id == t_k
    assert rr_tve.scale_value == 1

    # По RU-TVE разослано обновление region:updated с пустыми слотами
    tve_upd = next(
        e["args"][0]
        for e in evs_k
        if e["name"] == "region:updated" and e["args"][0]["region_id"] == "RU-TVE"
    )
    assert tve_upd["region"]["scale_cells"] == [t_k, None, None]
    assert tve_upd["region"]["duel"]["is_active"] is False

    ck.disconnect()
    cz.disconnect()


def test_border_loss_does_not_evict_when_another_bordering_region_remains(
    app, engine, fake_clock, seed_questions
):
    """Если у команды остаётся хотя бы один другой граничащий регион, игрока НЕ выкидывает."""
    from app.extensions import socketio
    from app.models import Player, Room, RoomRegion

    code, team_ids, players = _start_playing_room(
        engine, fake_clock, seed_questions, scale_length=3, team_sizes=(1, 1)
    )
    t_k, t_z = team_ids[0], team_ids[1]
    pk, pz = players[t_k][0], players[t_z][0]
    tok_k = db.session.get(Player, pk).session_token

    # K владеет RU-MOS И RU-SMO — оба граничат с RU-TVE!
    assert "RU-MOS" in engine.graph.neighbors("RU-TVE")
    assert "RU-SMO" in engine.graph.neighbors("RU-TVE")

    room = db.session.query(Room).filter_by(code=code).one()
    rr_smo = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-SMO").one()
    rr_smo.owner_team_id = t_k
    rr_smo.scale_team_id = t_k
    rr_smo.scale_value = 3

    rr_vla = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-VLA").one()
    rr_vla.owner_team_id = t_z
    rr_vla.scale_team_id = t_z
    rr_vla.scale_value = 3

    rr_mos = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-MOS").one()
    rr_mos.scale_team_id = t_z
    rr_mos.scale_value = 2
    db.session.commit()

    ck = socketio.test_client(app)
    ck.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_k})
    ck.get_received()

    # Игрок K атакует RU-TVE
    q_tve, _ = engine.enter_region(code, pk, "RU-TVE")
    ck.get_received()

    # Z захватывает RU-MOS, но у K остаётся RU-SMO (граничит с RU-TVE)
    q_mos, _ = engine.enter_region(code, pz, "RU-MOS")
    res_mos, _ = engine.answer_question(
        code, pz, q_mos["attempt_id"], _correct_idx(q_mos["question"]["id"])
    )
    assert res_mos["owner_team_id"] == t_z

    evs_k = ck.get_received()
    assert not any(e["name"] == "region_access_lost" for e in evs_k)

    # Игрок K всё ещё в RU-TVE и спокойно отвечает на свой вопрос
    res_tve, _ = engine.answer_question(
        code, pk, q_tve["attempt_id"], _correct_idx(q_tve["question"]["id"])
    )
    assert res_tve["is_correct"] is True
    assert res_tve["scale_cells"] == [t_k, None, None]

    ck.disconnect()


def test_team_elimination_resets_only_own_color_scale_and_preserves_damaged_defender_scale(
    app, engine, fake_clock, seed_questions
):
    """При полном выбывании команды (0 регионов) сбрасывается только шкала в её цвете, а повреждённая шкала защитников остаётся."""
    from app.extensions import socketio
    from app.models import Player, Room, RoomRegion, Team

    code, team_ids, players = _start_playing_room(
        engine,
        fake_clock,
        seed_questions,
        scale_length=3,
        team_sizes=(1, 1, 1),
    )
    t_k, t_z, t_w = team_ids[0], team_ids[1], team_ids[2]
    pz = players[t_z][0]
    tok_z = db.session.get(Player, pz).session_token

    room = db.session.query(Room).filter_by(code=code).one()

    # Z получает соседний к RU-MOS регион RU-VLA; RU-MOS — единственный регион K и почти захвачен Z
    rr_vla = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-VLA").one()
    rr_vla.owner_team_id = t_z
    rr_vla.scale_team_id = t_z
    rr_vla.scale_value = 3

    rr_mos = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-MOS").one()
    rr_mos.scale_team_id = t_z
    rr_mos.scale_value = 2

    # 1. Нейтральный RU-TVE: K успела перевести шкалу в свой цвет ([K, K, None]) -> должен сброситься в 0
    rr_tve = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-TVE").one()
    rr_tve.owner_team_id = None
    rr_tve.scale_team_id = t_k
    rr_tve.scale_value = 2

    # 2. Чужой RU-YAR (владелец W): K успела перевести шкалу в свой цвет ([K, None, None]) -> должен сброситься в 0 (owner=W)
    rr_yar = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-YAR").one()
    rr_yar.owner_team_id = t_w
    rr_yar.scale_team_id = t_k
    rr_yar.scale_value = 1

    # 3. Чужой RU-RYA (владелец W): K только уменьшила шкалу защитников ([W, None, None]) -> НЕ трогать!
    rr_rya = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-RYA").one()
    rr_rya.owner_team_id = t_w
    rr_rya.scale_team_id = t_w
    rr_rya.scale_value = 1

    db.session.commit()

    cz = socketio.test_client(app)
    cz.emit("room:join", {"room_code": code, "role": "player", "player_token": tok_z})
    cz.get_received()

    # Z захватывает последний регион K (RU-MOS) -> K выбывает (0 регионов)!
    q_mos, _ = engine.enter_region(code, pz, "RU-MOS")
    res_mos, _ = engine.answer_question(
        code, pz, q_mos["attempt_id"], _correct_idx(q_mos["question"]["id"])
    )
    assert res_mos["owner_team_id"] == t_z
    assert db.session.get(Team, t_k).is_eliminated is True

    # Проверяем БД:
    # 1. Нейтральный RU-TVE -> 0 / нейтральный
    rr_tve = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-TVE").one()
    assert rr_tve.owner_team_id is None
    assert rr_tve.scale_team_id is None
    assert rr_tve.scale_value == 0

    # 2. Чужой RU-YAR -> владелец W сохранён, цвет выбывшей K убран (scale = 0)
    rr_yar = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-YAR").one()
    assert rr_yar.owner_team_id == t_w
    assert rr_yar.scale_team_id is None
    assert rr_yar.scale_value == 0

    # 3. Чужой RU-RYA -> уменьшенная шкала защитников W осталась без изменений!
    rr_rya = db.session.query(RoomRegion).filter_by(room_id=room.id, region_id="RU-RYA").one()
    assert rr_rya.owner_team_id == t_w
    assert rr_rya.scale_team_id == t_w
    assert rr_rya.scale_value == 1

    # Проверяем, что обновления по RU-TVE и RU-YAR разосланы по Socket.IO
    evs_z = cz.get_received()
    updated_ids = {
        e["args"][0]["region_id"]: e["args"][0]["region"]
        for e in evs_z
        if e["name"] == "region:updated"
    }
    assert "RU-TVE" in updated_ids
    assert updated_ids["RU-TVE"]["scale_cells"] == [None, None, None]
    assert "RU-YAR" in updated_ids
    assert updated_ids["RU-YAR"]["owner_team_id"] == t_w
    assert updated_ids["RU-YAR"]["scale_cells"] == [None, None, None]

    cz.disconnect()

