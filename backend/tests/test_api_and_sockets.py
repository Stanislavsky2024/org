"""Интеграционные тесты REST API (admin + public) и Socket.IO обработчиков."""

from app.extensions import db, socketio
from app.game.graph import KALININGRAD_ID
from app.models import Question


def test_admin_auth_and_room_crud_rest(client, admin_headers):
    # Неверный пароль -> 401 UNAUTHORIZED
    res_bad = client.post("/api/admin/login", json={"password": "wrong"})
    assert res_bad.status_code == 401
    assert res_bad.get_json()["error"] == "UNAUTHORIZED"

    # Без токена -> 401
    assert client.get("/api/admin/rooms").status_code == 401

    # Создание комнаты
    res_create = client.post(
        "/api/admin/rooms",
        headers=admin_headers,
        json={"team_count": 3, "max_players_per_team": 2, "scale_length": 2, "duration_minutes": 15},
    )
    assert res_create.status_code == 201
    body = res_create.get_json()
    code = body["room"]["code"]
    assert body["join_path"] == f"/room/{code}"
    assert body["projector_path"] == f"/projector/{code}"
    assert len(body["room"]["regions"]) == 82
    assert len(body["room"]["teams"]) == 3
    assert body["room"]["config"]["duration_seconds"] == 900

    # Список комнат и публичный GET
    res_list = client.get("/api/admin/rooms", headers=admin_headers)
    assert res_list.status_code == 200
    assert res_list.get_json()["rooms"][0]["code"] == code

    res_pub = client.get(f"/api/rooms/{code}")
    assert res_pub.status_code == 200
    assert res_pub.get_json()["room"]["code"] == code

    # Несуществующая комната -> 404 NOT_FOUND
    res_404 = client.get("/api/rooms/NOPE99")
    assert res_404.status_code == 404
    assert res_404.get_json()["error"] == "NOT_FOUND"


def test_player_join_session_recovery_and_full_socket_flow(
    app, client, engine, fake_clock, admin_token, admin_headers, seed_questions
):
    seed_questions(["RU-MOS", "RU-TVE", "RU-SVE", KALININGRAD_ID], per_region=5)

    # 1. Админ создаёт комнату на 2 команды по 1 игроку (max_players_per_team=1)
    res_room = client.post(
        "/api/admin/rooms",
        headers=admin_headers,
        json={"team_count": 2, "max_players_per_team": 1, "scale_length": 2, "duration_minutes": 20},
    )
    code = res_room.get_json()["room"]["code"]
    t1 = res_room.get_json()["room"]["teams"][0]["id"]
    t2 = res_room.get_json()["room"]["teams"][1]["id"]

    # 2. Регистрация двух игроков через REST
    j1 = client.post(f"/api/rooms/{code}/join", json={"first_name": "Иван", "last_name": "Петров"})
    j2 = client.post(f"/api/rooms/{code}/join", json={"first_name": "Мария", "last_name": "Иванова"})
    assert j1.status_code == 201 and j2.status_code == 201
    p1_tok = j1.get_json()["player"]["session_token"]
    p2_tok = j2.get_json()["player"]["session_token"]

    # Восстановление сессии через /me
    me_bad = client.get(f"/api/rooms/{code}/me", headers={"X-Player-Token": "invalid"})
    assert me_bad.status_code == 401
    me_ok = client.get(f"/api/rooms/{code}/me", headers={"X-Player-Token": p1_tok})
    assert me_ok.status_code == 200
    assert me_ok.get_json()["player"]["first_name"] == "Иван"
    assert me_ok.get_json()["active_question"] is None

    # 3. Подключение Socket.IO клиентов (p1, p2, admin, projector)
    c1 = socketio.test_client(app)
    c2 = socketio.test_client(app)
    c_admin = socketio.test_client(app)
    c_proj = socketio.test_client(app)

    # Неверный токен админа -> room:error UNAUTHORIZED
    c_admin.emit("room:join", {"room_code": code, "role": "admin", "admin_token": "bad"})
    err_ev = c_admin.get_received()
    assert err_ev[0]["name"] == "room:error"
    assert err_ev[0]["args"][0]["code"] == "UNAUTHORIZED"

    # Корректный вход всех клиентов
    c_admin.emit("room:join", {"room_code": code, "role": "admin", "admin_token": admin_token})
    c_proj.emit("room:join", {"room_code": code, "role": "projector"})
    c1.emit("room:join", {"room_code": code, "role": "player", "player_token": p1_tok})
    c2.emit("room:join", {"room_code": code, "role": "player", "player_token": p2_tok})

    assert any(e["name"] == "room:state" for e in c1.get_received())
    c2.get_received()
    c_proj.get_received()

    # 4. Выбор команды в лобби, проверка TEAM_FULL и выхода (team_id=None)
    c1.emit("lobby:select_team", {"team_id": t1})
    c2.emit("lobby:select_team", {"team_id": t1})  # Лимит 1 -> TEAM_FULL
    rec2 = c2.get_received()
    assert any(e["name"] == "room:error" and e["args"][0]["code"] == "TEAM_FULL" for e in rec2)

    # c1 выходит -> c2 входит -> c1 занимает t2 -> затем меняются обратно
    c1.emit("lobby:select_team", {"team_id": None})
    c1.emit("lobby:select_team", {"team_id": t1})
    c2.emit("lobby:select_team", {"team_id": t2})
    c1.get_received()
    c2.get_received()

    # 5. Админ запускает Фазу А
    res_sel = client.post(f"/api/admin/rooms/{code}/start-selection", headers=admin_headers)
    assert res_sel.status_code == 200
    assert res_sel.get_json()["room"]["status"] == "starting_selection"

    fake_clock.advance(20)
    c1.emit("selection:vote", {"region_id": "RU-MOS"})
    c2.emit("selection:vote", {"region_id": "RU-SVE"})
    sel_evs = c_proj.get_received()
    assert any(e["name"] == "selection:updated" for e in sel_evs)

    # 6. Админ запускает основную игру (Фаза Б)
    res_start = client.post(f"/api/admin/rooms/{code}/start-game", headers=admin_headers)
    assert res_start.status_code == 200
    assert res_start.get_json()["room"]["status"] == "playing"

    # p1 входит в атаку на соседнюю RU-TVE
    c1.get_received()
    c1.emit("region:enter", {"region_id": "RU-TVE"})
    rec1 = c1.get_received()
    q_ev = next(e for e in rec1 if e["name"] == "question:assigned")
    q_payload = q_ev["args"][0]
    assert q_payload["region_id"] == "RU-TVE"

    # Проверка восстановления active_question через /api/rooms/{code}/me
    me_active = client.get(f"/api/rooms/{code}/me", headers={"X-Player-Token": p1_tok})
    assert me_active.get_json()["active_question"]["attempt_id"] == q_payload["attempt_id"]

    # Ответ на 2 вопроса (scale_length=2) -> захват RU-TVE!
    for _ in range(2):
        qid = q_payload["question"]["id"]
        correct_idx = db.session.get(Question, qid).correct_index
        c1.emit("question:answer", {"attempt_id": q_payload["attempt_id"], "option_index": correct_idx})
        ans_evs = c1.get_received()
        res_ev = next(e for e in ans_evs if e["name"] == "question:result")["args"][0]
        q_payload = res_ev["next_question"]
    assert res_ev["battle_ended"] is True
    assert res_ev["battle_end_reason"] == "captured"

    # 7. Админ запускает блиц «Калининград» (Фаза В) и затем завершает игру (Фаза Г)
    res_kgd = client.post(f"/api/admin/rooms/{code}/start-kaliningrad", headers=admin_headers)
    assert res_kgd.status_code == 200
    assert res_kgd.get_json()["room"]["timers"]["kaliningrad_status"] == "active"

    c_proj.get_received()
    res_fin = client.post(f"/api/admin/rooms/{code}/finish", headers=admin_headers)
    assert res_fin.status_code == 200
    assert res_fin.get_json()["room"]["status"] == "finished"

    fin_evs = c_proj.get_received()
    game_fin = next(e for e in fin_evs if e["name"] == "game:finished")["args"][0]
    assert game_fin["leaderboard"]["teams"][0]["team_id"] == t1
    assert game_fin["leaderboard"]["teams"][0]["regions_count"] == 2

    c1.disconnect()
    c2.disconnect()
    c_admin.disconnect()
    c_proj.disconnect()


def test_socket_disconnect_releases_region_slot_and_broadcasts_update(
    app, client, engine, fake_clock, admin_headers, seed_questions
):
    seed_questions(["RU-MOS", "RU-TVE", "RU-SVE"], per_region=4)

    res_room = client.post(
        "/api/admin/rooms",
        headers=admin_headers,
        json={"team_count": 2, "max_players_per_team": 3, "scale_length": 3, "duration_minutes": 20},
    )
    code = res_room.get_json()["room"]["code"]
    t1 = res_room.get_json()["room"]["teams"][0]["id"]
    t2 = res_room.get_json()["room"]["teams"][1]["id"]

    j1 = client.post(f"/api/rooms/{code}/join", json={"first_name": "А", "last_name": "Один"}).get_json()
    j2 = client.post(f"/api/rooms/{code}/join", json={"first_name": "Б", "last_name": "Два"}).get_json()
    j3 = client.post(f"/api/rooms/{code}/join", json={"first_name": "В", "last_name": "Три"}).get_json()
    j4 = client.post(f"/api/rooms/{code}/join", json={"first_name": "Г", "last_name": "Четыре"}).get_json()

    engine.select_team(code, j1["player"]["id"], t1)
    engine.select_team(code, j2["player"]["id"], t1)
    engine.select_team(code, j3["player"]["id"], t1)
    engine.select_team(code, j4["player"]["id"], t2)

    engine.start_selection(code)
    fake_clock.advance(20)
    for pid in (j1["player"]["id"], j2["player"]["id"], j3["player"]["id"]):
        engine.vote_starting_region(code, pid, "RU-MOS")
    engine.vote_starting_region(code, j4["player"]["id"], "RU-SVE")
    engine.start_game(code)

    c1 = socketio.test_client(app)
    c2 = socketio.test_client(app)
    c3 = socketio.test_client(app)
    c_proj = socketio.test_client(app)

    c1.emit("room:join", {"room_code": code, "role": "player", "player_token": j1["player"]["session_token"]})
    c2.emit("room:join", {"room_code": code, "role": "player", "player_token": j2["player"]["session_token"]})
    c3.emit("room:join", {"room_code": code, "role": "player", "player_token": j3["player"]["session_token"]})
    c_proj.emit("room:join", {"room_code": code, "role": "projector"})

    c1.emit("region:enter", {"region_id": "RU-TVE"})
    c2.emit("region:enter", {"region_id": "RU-TVE"})
    c3.get_received()
    c_proj.get_received()

    # 3-й игрок команды 1 заблокирован (2/2)
    c3.emit("region:enter", {"region_id": "RU-TVE"})
    err = next(e for e in c3.get_received() if e["name"] == "room:error")["args"][0]
    assert err["code"] == "TEAM_SLOTS_FULL"

    # c1 отключается -> слот освобождается и проектор получает region:updated
    c1.disconnect()
    proj_evs = c_proj.get_received()
    upd = next(e for e in proj_evs if e["name"] == "region:updated")["args"][0]
    assert upd["region_id"] == "RU-TVE"
    assert upd["region"]["duel"]["slots"] == {str(t1): 1}

    # Теперь c3 успешно занимает освободившийся слот!
    c3.emit("region:enter", {"region_id": "RU-TVE"})
    assert any(e["name"] == "question:assigned" for e in c3.get_received())

    c2.disconnect()
    c3.disconnect()
    c_proj.disconnect()


def test_socketio_cors_allows_same_origin_behind_proxy_and_blocks_foreign(app):
    from app import _build_socketio_cors_allowed_origins
    from app.config import parse_cors_origins

    # 1. Парсинг CORS_ORIGINS: wildcard и удаление хвостового '/'
    assert parse_cors_origins("*") == "*"
    assert parse_cors_origins("https://raceforregions.ru/, http://localhost:5173/") == [
        "https://raceforregions.ru",
        "http://localhost:5173",
    ]

    # 2. Same-origin за Traefik/Nginx (X-Forwarded-Proto: https) разрешён даже при дефолтном CORS_ORIGINS
    validator = _build_socketio_cors_allowed_origins(["http://localhost:5173"])
    proxy_env = {
        "wsgi.url_scheme": "http",
        "HTTP_HOST": "raceforregions.ru",
        "HTTP_X_FORWARDED_PROTO": "https",
        "HTTP_ORIGIN": "https://raceforregions.ru",
    }
    assert validator("https://raceforregions.ru", proxy_env) is True
    assert validator("http://localhost:5173", proxy_env) is True
    assert validator("https://evil.example", proxy_env) is False

    # Даже если X-Forwarded-Proto не доехал на WebSocket-апгрейде или Host содержит :443
    ws_no_proto_env = {
        "wsgi.url_scheme": "http",
        "HTTP_HOST": "raceforregions.ru:443",
        "HTTP_ORIGIN": "https://raceforregions.ru",
    }
    assert validator("https://raceforregions.ru", ws_no_proto_env) is True
    assert validator("https://evil.example", ws_no_proto_env) is False

    # 3. Проверка реального Engine.IO handshake через WSGI с заголовками reverse-proxy
    eio_server = socketio.server.eio
    assert eio_server._cors_allowed_origins(proxy_env) == ["https://raceforregions.ru"]

    evil_env = {**proxy_env, "HTTP_ORIGIN": "https://evil.example"}
    assert eio_server._cors_allowed_origins(evil_env) == []

    # 4. Wildcard '*' разрешает любой origin
    assert _build_socketio_cors_allowed_origins("*") == "*"
    assert _build_socketio_cors_allowed_origins(["*"]) == "*"


def test_admin_delete_room_cleans_db_runtime_and_notifies_clients(
    app, client, engine, fake_clock, admin_headers, seed_questions
):
    from app.models import GameEvent, Player, Room, RoomRegion, Team, TeamUsedQuestion

    seed_questions(["RU-MOS", "RU-TVE", "RU-SVE"], per_region=4)
    questions_before = db.session.query(Question.id).count()

    # Создаём комнату и доводим её до активного вопроса (чтобы появились TeamUsedQuestion, события и активный слот)
    res_room = client.post(
        "/api/admin/rooms",
        headers=admin_headers,
        json={"team_count": 2, "max_players_per_team": 3, "scale_length": 3, "duration_minutes": 20},
    )
    assert res_room.status_code == 201
    code = res_room.get_json()["room"]["code"]
    t1 = res_room.get_json()["room"]["teams"][0]["id"]
    t2 = res_room.get_json()["room"]["teams"][1]["id"]

    j1 = client.post(f"/api/rooms/{code}/join", json={"first_name": "А", "last_name": "Один"}).get_json()
    j2 = client.post(f"/api/rooms/{code}/join", json={"first_name": "Б", "last_name": "Два"}).get_json()
    engine.select_team(code, j1["player"]["id"], t1)
    engine.select_team(code, j2["player"]["id"], t2)
    engine.start_selection(code)
    fake_clock.advance(20)
    engine.vote_starting_region(code, j1["player"]["id"], "RU-MOS")
    engine.vote_starting_region(code, j2["player"]["id"], "RU-SVE")
    engine.start_game(code)
    engine.enter_region(code, j1["player"]["id"], "RU-TVE")

    room_id = db.session.query(Room.id).filter_by(code=code).scalar()
    assert db.session.query(TeamUsedQuestion).filter_by(room_id=room_id).count() >= 1

    # Подключаем проектор, чтобы проверить получение room:deleted
    c_proj = socketio.test_client(app)
    c_proj.emit("room:join", {"room_code": code, "role": "projector"})
    c_proj.get_received()

    # Без токена -> 401
    assert client.delete(f"/api/admin/rooms/{code}").status_code == 401

    # Несуществующая комната -> 404
    res_404 = client.delete("/api/admin/rooms/NOPE99", headers=admin_headers)
    assert res_404.status_code == 404
    assert res_404.get_json()["error"] == "NOT_FOUND"

    # Удаляем комнату
    res_del = client.delete(f"/api/admin/rooms/{code}", headers=admin_headers)
    assert res_del.status_code == 200
    body = res_del.get_json()
    assert body["deleted"] is True
    assert body["code"] == code

    # Проектор получил room:deleted
    proj_evs = c_proj.get_received()
    assert any(e["name"] == "room:deleted" and e["args"][0]["code"] == code for e in proj_evs)

    # Комната исчезла из API и всех связанных таблиц БД
    assert client.get(f"/api/rooms/{code}").status_code == 404
    assert client.get(f"/api/admin/rooms/{code}", headers=admin_headers).status_code == 404
    rooms_list = client.get("/api/admin/rooms", headers=admin_headers).get_json()["rooms"]
    assert all(r["code"] != code for r in rooms_list)

    assert db.session.query(Room).filter_by(id=room_id).count() == 0
    assert db.session.query(Team).filter_by(room_id=room_id).count() == 0
    assert db.session.query(Player).filter_by(room_id=room_id).count() == 0
    assert db.session.query(RoomRegion).filter_by(room_id=room_id).count() == 0
    assert db.session.query(GameEvent).filter_by(room_id=room_id).count() == 0
    assert db.session.query(TeamUsedQuestion).filter_by(room_id=room_id).count() == 0

    # Общая таблица вопросов не затронута!
    assert db.session.query(Question.id).count() == questions_before

    c_proj.disconnect()


def test_admin_kick_player_in_lobby_rejoin_and_in_active_duel(
    app, client, engine, fake_clock, admin_headers, seed_questions
):
    """Кик игрока в лобби (с повторным входом без бана) и во время активной дуэли."""
    seed_questions(["RU-MOS", "RU-TVE", "RU-YAR", "RU-KOS", "RU-SVE"], per_region=4)

    res_room = client.post(
        "/api/admin/rooms",
        headers=admin_headers,
        json={"team_count": 2, "max_players_per_team": 3, "scale_length": 3, "duration_minutes": 20},
    )
    code = res_room.get_json()["room"]["code"]
    t1 = res_room.get_json()["room"]["teams"][0]["id"]
    t2 = res_room.get_json()["room"]["teams"][1]["id"]

    # 1. Игрок заходит в лобби, выбирает команду, подключает сокет
    j1 = client.post(f"/api/rooms/{code}/join", json={"first_name": "Иван", "last_name": "Петров"}).get_json()
    p1_id = j1["player"]["id"]
    p1_tok = j1["player"]["session_token"]
    engine.select_team(code, p1_id, t1)

    c1 = socketio.test_client(app)
    c1.emit("room:join", {"room_code": code, "role": "player", "player_token": p1_tok})
    c1.get_received()

    # Без токена админа -> 401
    assert client.post(f"/api/admin/rooms/{code}/players/{p1_id}/kick").status_code == 401

    # Админ кикает p1 в лобби
    res_kick = client.post(f"/api/admin/rooms/{code}/players/{p1_id}/kick", headers=admin_headers)
    assert res_kick.status_code == 200
    assert res_kick.get_json()["kicked"] is True
    assert res_kick.get_json()["player_id"] == p1_id

    # Кикнутый сокет получил player_kicked
    evs_c1 = c1.get_received()
    assert any(e["name"] == "player_kicked" and e["args"][0]["player_id"] == p1_id for e in evs_c1)

    # Старый токен больше недействителен (401)
    assert client.get(f"/api/rooms/{code}/me", headers={"X-Player-Token": p1_tok}).status_code == 401
    c1.disconnect()

    # БЕЗ БАНА: игрок с тем же именем и фамилией свободно регистрируется заново!
    j1_rejoin = client.post(f"/api/rooms/{code}/join", json={"first_name": "Иван", "last_name": "Петров"})
    assert j1_rejoin.status_code == 201
    p1_new_id = j1_rejoin.get_json()["player"]["id"]
    p1_new_tok = j1_rejoin.get_json()["player"]["session_token"]
    assert p1_new_tok != p1_tok

    # 2. Проверка кика во время активной дуэли
    j2 = client.post(f"/api/rooms/{code}/join", json={"first_name": "Анна", "last_name": "Смирнова"}).get_json()
    p2_id = j2["player"]["id"]
    p2_tok = j2["player"]["session_token"]

    engine.select_team(code, p1_new_id, t1)
    engine.select_team(code, p2_id, t2)
    engine.start_selection(code)
    fake_clock.advance(20)
    engine.vote_starting_region(code, p1_new_id, "RU-MOS")
    engine.vote_starting_region(code, p2_id, "RU-KOS")
    engine.start_game(code)

    c1_new = socketio.test_client(app)
    c2 = socketio.test_client(app)
    c1_new.emit("room:join", {"room_code": code, "role": "player", "player_token": p1_new_tok})
    c2.emit("room:join", {"room_code": code, "role": "player", "player_token": p2_tok})
    c1_new.get_received()
    c2.get_received()

    # Оба игрока входят в общий соседний регион RU-YAR -> активная дуэль T1 vs T2
    engine.enter_region(code, p1_new_id, "RU-YAR")
    engine.enter_region(code, p2_id, "RU-YAR")
    c1_new.get_received()
    c2.get_received()

    # Админ кикает p1_new прямо из дуэли
    res_kick_duel = client.post(
        f"/api/admin/rooms/{code}/players/{p1_new_id}/kick", headers=admin_headers
    )
    assert res_kick_duel.status_code == 200
    snap_after = res_kick_duel.get_json()["room"]
    assert snap_after["regions"]["RU-YAR"]["duel"]["slots"] == {str(t2): 1}

    # Кикнутый игрок получил player_kicked, а соперник c2 получил region:updated и room:state
    assert any(e["name"] == "player_kicked" for e in c1_new.get_received())
    c2_evs = c2.get_received()
    assert any(e["name"] == "region:updated" and e["args"][0]["region_id"] == "RU-YAR" for e in c2_evs)
    assert any(e["name"] == "room:state" for e in c2_evs)

    c1_new.disconnect()
    c2.disconnect()

