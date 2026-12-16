"""Тесты Фазы А (выбор стартовых субъектов РФ)."""

import pytest

from app.game.graph import KALININGRAD_ID
from app.game.runtime import GameError


def _setup_lobby_with_teams(engine, team_count=4, players_per_team=(2, 2, 1, 0)):
    snap = engine.create_room(team_count=team_count, max_players_per_team=5, scale_length=3, duration_minutes=20)
    code = snap["code"]
    team_ids = [t["id"] for t in snap["teams"]]
    players_by_team = {tid: [] for tid in team_ids}

    for tid, count in zip(team_ids, players_per_team):
        for i in range(count):
            p, _ = engine.join_room_player(code, f"Игрок{i}", f"Команды{tid}")
            engine.select_team(code, p["id"], tid)
            players_by_team[tid].append(p["id"])

    return code, team_ids, players_by_team


def test_empty_teams_eliminated_and_discussion_timer_locks_voting(engine, fake_clock):
    code, team_ids, players = _setup_lobby_with_teams(engine, team_count=4, players_per_team=(2, 1, 0, 0))

    snap = engine.start_selection(code)
    assert snap["status"] == "starting_selection"
    assert snap["selection"]["voting_open"] is False

    teams_map = {t["id"]: t for t in snap["teams"]}
    assert teams_map[team_ids[0]]["is_eliminated"] is False
    assert teams_map[team_ids[1]]["is_eliminated"] is False
    assert teams_map[team_ids[2]]["is_eliminated"] is True
    assert teams_map[team_ids[3]]["is_eliminated"] is True

    # Во время 20-секундного обсуждения голосовать нельзя
    with pytest.raises(GameError) as exc:
        engine.vote_starting_region(code, players[team_ids[0]][0], "RU-MOS")
    assert exc.value.code == "VOTING_LOCKED"

    # После 20 секунд голосование открывается
    fake_clock.advance(20)
    snap2 = engine.get_room_snapshot(code)
    assert snap2["selection"]["voting_open"] is True

    opened = engine.handle_selection_discussion_end(code)
    assert opened is not None and opened["voting_open"] is True


def test_unanimous_lock_bfs_distance_and_clearing_nearby_votes(engine, fake_clock):
    code, team_ids, players = _setup_lobby_with_teams(engine, team_count=3, players_per_team=(2, 2, 1))
    t1, t2, t3 = team_ids

    engine.start_selection(code)
    fake_clock.advance(20)

    # Нельзя голосовать за Калининград
    with pytest.raises(GameError) as exc:
        engine.vote_starting_region(code, players[t1][0], KALININGRAD_ID)
    assert exc.value.code == "REGION_FORBIDDEN"

    # Команда 2 голосует за RU-TVE (расстояние 1 от RU-MOS) и RU-YAR (расстояние 1 от RU-MOS)
    # Команда 3 голосует за RU-KAM (далеко, BFS >> 3)
    res_t2_a = engine.vote_starting_region(code, players[t2][0], "RU-TVE")
    assert res_t2_a["locked_event"] is None

    # Один игрок команды 1 голосует за RU-MOS — пока 50%, не зафиксировано
    res_t1_a = engine.vote_starting_region(code, players[t1][0], "RU-MOS")
    assert res_t1_a["locked_event"] is None

    # Второй игрок команды 1 голосует за RU-MOS -> 100% голосов -> мгновенная фиксация!
    res_t1_b = engine.vote_starting_region(code, players[t1][1], "RU-MOS")
    assert res_t1_b["locked_event"] == {
        "team_id": t1,
        "region_id": "RU-MOS",
        "cleared_team_ids": [t2],
    }
    assert res_t1_b["event"]["event_type"] == "start_locked"
    # Голос команды 2 за RU-TVE (BFS=1 от RU-MOS) сброшен!
    assert str(t2) not in res_t1_b["votes_by_team"]
    # Регион RU-MOS принадлежит команде 1 с полной шкалой
    assert res_t1_b["regions"]["RU-MOS"]["owner_team_id"] == t1
    assert res_t1_b["regions"]["RU-MOS"]["scale_value"] == 3

    # Команда 1 уже зафиксирована -> TEAM_ALREADY_LOCKED
    with pytest.raises(GameError) as exc:
        engine.vote_starting_region(code, players[t1][0], "RU-KAM")
    assert exc.value.code == "TEAM_ALREADY_LOCKED"

    # Проверка BFS < 2 (минимум 1 промежуточный регион):
    # RU-MOS -> RU-MOS == 0, RU-MOS -> RU-TVE == 1 -> DISTANCE_TOO_CLOSE
    assert engine.graph.distance("RU-MOS", "RU-TVE") == 1
    assert engine.graph.distance("RU-MOS", "RU-NGR") == 2
    for too_close in ("RU-MOS", "RU-TVE"):
        with pytest.raises(GameError) as exc:
            engine.vote_starting_region(code, players[t2][0], too_close)
        assert exc.value.code == "DISTANCE_TOO_CLOSE"

    # На расстоянии >= 2 (например, RU-NGR, между RU-MOS и RU-NGR есть 1 регион RU-TVE) голосовать можно
    res_t2_ok = engine.vote_starting_region(code, players[t2][0], "RU-NGR")
    assert res_t2_ok["locked_event"] is None

    # На расстоянии >= 2 (например, RU-SVE) голосовать можно
    assert engine.graph.distance("RU-MOS", "RU-SVE") >= 2
    res_t3 = engine.vote_starting_region(code, players[t3][0], "RU-SVE")
    # У команды 3 всего 1 игрок -> 100% голосов -> сразу зафиксировано!
    assert res_t3["locked_event"]["team_id"] == t3
    assert res_t3["locked_event"]["region_id"] == "RU-SVE"


def test_start_game_auto_selects_for_unlocked_teams(engine, fake_clock):
    code, team_ids, players = _setup_lobby_with_teams(engine, team_count=4, players_per_team=(3, 2, 1, 0))
    t1, t2, t3, t4 = team_ids

    engine.start_selection(code)
    fake_clock.advance(20)

    # Команда 1: 2 голоса за RU-KDA и 1 голос за RU-SVE -> не 100%, но большинство за RU-KDA
    engine.vote_starting_region(code, players[t1][0], "RU-KDA")
    engine.vote_starting_region(code, players[t1][1], "RU-KDA")
    engine.vote_starting_region(code, players[t1][2], "RU-SVE")

    # Команда 2: вообще не голосовала (автовыбор на BFS >= 3)
    # Команда 3: 1 игрок голосует за RU-KAM -> сразу зафиксирована
    engine.vote_starting_region(code, players[t3][0], "RU-KAM")

    snap = engine.start_game(code)
    assert snap["status"] == "playing"
    assert snap["timers"]["game_started_at"] is not None
    assert snap["timers"]["game_ends_at"] is not None

    teams_map = {t["id"]: t for t in snap["teams"]}
    # Команда 1 должна получить RU-KDA (большинство голосов)
    assert teams_map[t1]["start_region_id"] == "RU-KDA"
    assert teams_map[t1]["start_region_locked"] is True

    # Команда 2 должна получить случайный валидный регион на BFS >= 2 от RU-KDA и RU-KAM и не RU-KGD
    t2_start = teams_map[t2]["start_region_id"]
    assert t2_start is not None
    assert t2_start != KALININGRAD_ID
    assert teams_map[t2]["start_region_locked"] is True
    assert engine.graph.distance(t2_start, "RU-KDA") >= 2
    assert engine.graph.distance(t2_start, "RU-KAM") >= 2

    # Команда 3 осталась на RU-KAM
    assert teams_map[t3]["start_region_id"] == "RU-KAM"

    # Пустая команда 4 не получила регион и остаётся выбывшей
    assert teams_map[t4]["is_eliminated"] is True
    assert teams_map[t4]["start_region_id"] is None
    assert teams_map[t4]["regions_count"] == 0
