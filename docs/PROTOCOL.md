# Контракт API и WebSocket — «Гонка за регионами»

> **Единый источник правды (Single Source of Truth)** по REST API, Socket.IO событиям, структуре JSON-ответов и игровым инвариантам. Не изменяйте имена событий и формат payload без синхронного обновления этого документа.

---

## 1. Общие правила и конфигурация

- **Базовый URL REST API:** `/api`
- **Точка подключения Socket.IO:** `/socket.io` (протокол Engine.IO / Socket.IO v4)
- **Формат времени:** ISO-8601 UTC (`"2026-12-14T10:30:00.000Z"`). Все клиентские таймеры синхронизируются с `server_time` из ответов/событий сервера.
- **Справочник карты:** `backend/app/data/regions.json` (82 региона РФ по состоянию на 2018 год; Москва, Санкт-Петербург и Севастополь объединены со своими окружающими регионами — `RU-MOS`, `RU-LEN`, `RU-CR`).
  - Особые рёбра: `RU-SAK ↔ RU-KHA`, `RU-SAK ↔ RU-KAM`, `RU-CR ↔ RU-KDA` (Крымский мост, 2018).
  - Калининградская область (`RU-KGD`) имеет `neighbors: []` и разыгрывается только в ивенте Фазы В.
- **Авторитетность сервера:** расчёт BFS-дистанций, шкалы контроля, слотов 2×2, проверка ответов, выбор неповторяющихся вопросов и все таймеры (20 с, 30 с, 60 с, 20 мин) выполняются строго на бэкенде.
- **Socket.IO комнаты:**
  - `room:{code}` — все подключённые клиенты комнаты (админ, проектор, игроки).
  - `room:{code}:team:{team_id}` — только игроки конкретной команды (для приватной доставки счёта во время блица «Калининград»).

### Единый формат ошибок REST API

```json
{
  "error": "ERROR_CODE",
  "message": "Человекочитаемое описание ошибки на русском языке"
}
```

Стандартные коды ошибок (`error` в REST и `code` в `room:error`):
- `UNAUTHORIZED` (401) — неверный пароль админа, недействительный или отсутствующий токен.
- `FORBIDDEN` (403) — действие недоступно для текущей роли или выбывшей команды.
- `NOT_FOUND` (404) — комната, команда, игрок или регион не найдены.
- `VALIDATION_ERROR` (400) — некорректные входные параметры.
- `INVALID_PHASE` (409) — действие запрещено в текущей фазе игры.
- `TEAM_FULL` (409) — в команде нет свободных слотов.
- `VOTING_LOCKED` (409) — ещё идёт 20-секундное обсуждение перед голосованием.
- `TEAM_ALREADY_LOCKED` (409) — стартовый субъект команды уже зафиксирован.
- `REGION_FORBIDDEN` (409) — регион недоступен (Калининград, заблокирован, не граничит с командой).
- `DISTANCE_TOO_CLOSE` (409) — BFS-дистанция до занятого стартового субъекта < 2 (менее 1 промежуточного региона).
- `DUEL_TEAMS_FULL` (409) — за субъект уже сражаются 2 команды.
- `TEAM_SLOTS_FULL` (409) — от команды уже отвечают 2 игрока по данному субъекту.
- `QUESTION_EXPIRED` (409) — 30-секундный таймер истёк или вопрос уже закрыт.
- `ANSWER_COOLDOWN` (409) — игрок пытается ответить до истечения 20-секундного кулдауна после ошибки/таймаута.
- `KALININGRAD_UNAVAILABLE` (409) — ивент уже запущен, завершён или игра не в фазе `playing`.

---

## 2. Игровые инварианты и крайние случаи

1. **Пустые команды при старте Фазы А:** при запуске выбора стартовых регионов команды с `0` участников автоматически помечаются неактивными (`is_eliminated = true`), чтобы не занимать стартовые субъекты на карте.
2. **Шкала контроля (длина $L$, по умолчанию 3):**
   - Состояние региона хранится как `(owner_team_id, scale_team_id, scale_value)` при $0 \le \text{scale\_value} \le L$.
   - Нейтральный регион: `owner = null`, `scale = [null, null, null]`. Захваченный командой `Z`: `owner = Z`, `scale = [Z, Z, Z]`.
   - **Одиночный захват нейтрального региона / атака без активного защитника** (нет активного игрока соперника в дуэли): верный ответ сдвигает шкалу на `+1` к своей команде (если на шкале оставался незавершённый прогресс другой команды, сначала списывает его до `0`, затем растит свой); **ошибка или таймаут вне активной дуэли шкалу контроля не меняют (изменение = `0`) и не начисляют очков сопернику**.
   - **Активная дуэль 2 команд (в регионе присутствуют игроки двух разных команд):**
     - На занятом регионе слот команды №1 закреплён за `owner = Z` (чтобы третья команда не могла вмешаться), слот №2 занимает первая атакующая команда `K`.
     - Каждый верный ответ сдвигает шкалу на 1 шаг в пользу своей команды.
     - Неправильный ответ или истечение 30-секундного таймера **при наличии активного игрока соперника в дуэли** сдвигает шкалу на 1 шаг **в пользу соперника**.
     - **Кейс третьей команды `B` на остаточной шкале:** если на регионе `owner = Z` после ухода прошлого захватчика `K` осталась промежуточная шкала `scale_team_id = K`, а затем атакует третья команда `B`, верный ответ `B` сначала списывает остаток `K` до `0`, а затем растит `B` до `L`.
   - **Выход захватчиков:** дуэль завершается, когда все игроки атакующей команды закрыли окно вопроса (защитники могут оставаться). Шкала сохраняется в текущем промежуточном состоянии.
   - **Смена владельца:** происходит строго при достижении `scale_value == L` новой командой. Если у прежнего владельца осталось 0 регионов, он помечается `is_eliminated = true`.
3. **Освобождение слотов при обрыве связи:** при событии `disconnect` (или по истечении 30-секундного таймера вопроса у оффлайн-игрока) его слот в `active_slots` региона автоматически освобождается, чтобы обрыв мобильного интернета не блокировал дуэль.
4. **Неповторяемость вопросов и мягкий fallback:** вопросы не повторяются в рамках одной команды за сессию (включая одновременные запросы двух сокомандников). Если у команды закончились все неиспользованные вопросы по данному региону, выполняется мягкий сброс истории использованных вопросов **только для этой пары `(team_id, region_id)`**, чтобы игра продолжалась без ошибок.
5. **Ивент «Калининград» (Фаза В):**
   - Запускается вручную админом в любой момент фазы `playing`.
   - Общий 20-минутный таймер игры **продолжает идти** во время блица.
   - На время 60-секундного блица обычные атаки по карте приостанавливаются, а открытые обычные окна вопросов закрываются **без штрафа**.
   - Участвуют все активные (`is_eliminated == false`) команды без лимита 2 игрока на команду.
   - Во время блица чужие очки скрыты везде (и у игроков, и на проекторе); каждая команда видит только свой текущий счёт.
   - По истечении 60 секунд побеждает команда с наибольшим счётом; при равенстве очков побеждает команда, **раньше** набравшая этот счёт (`kaliningrad_last_score_at`). Победитель получает `RU-KGD` навсегда (`is_locked = true`).
   - Если все команды набрали `0` очков, Калининград остаётся нейтральным (`owner_team_id = null`) и блокируется навсегда (`is_locked = true`) до конца игры.
6. **Штрафной кулдаун при ошибке, таймауте или добровольном выходе из вопроса (20 секунд / 10 секунд в «Калининграде»):**
   - При неправильном ответе, истечении 30-секундного таймера или добровольном выходе из активного вопроса (`region:leave` / переключение на другой регион) в обычном захвате сервер устанавливает персональный кулдаун на **20 секунд** (`cooldown_until`).
   - В 60-секундном блице «Калининград» при неправильном ответе или истечении таймера вопроса сервер устанавливает персональный кулдаун на **10 секунд** (`cooldown_until`).
   - При добровольном выходе из вопроса (`region:leave`) **прогресс шкалы контроля не изменяется**; выход из **своего** региона (`owner_team_id == player.team_id`) выполняется **без штрафа и без кулдауна**, а за выход из нейтрального или чужого региона накладывается 20-секундный кулдаун.
   - Кулдаун хранится на сервере для игрока и **никогда не сбрасывается** при закрытии/переоткрытии вопроса, переходе на другой субъект РФ, переподключении сокета или старте/завершении блица (сбрасывается только по истечении времени или завершении игры).
   - Ответы, отправленные раньше `cooldown_until`, отклоняются сервером с ошибкой `ANSWER_COOLDOWN` (без списания попытки).
   - 30-секундный таймер следующего вопроса (`expires_at`) откладывается до окончания кулдауна (`cooldown_until + 30 с`), чтобы игрок не терял время на чтение.
   - На клиенте во время кулдауна клики по вариантам заблокированы с отображением обратного отсчёта (без показа правильного ответа и пояснений).

---

## 3. REST API

### 3.1 Служебные и публичные эндпоинты

#### `GET /api/health`
Проверка состояния сервиса.
- **Response `200`:**
```json
{
  "status": "ok",
  "questions_count": 900
}
```

#### `GET /api/regions`
Возвращает полный справочник 82 регионов РФ из `backend/app/data/regions.json`.
- **Response `200`:**
```json
{
  "regions": [
    {
      "id": "RU-MOS",
      "name": "Московская область",
      "federal_district": "ЦФО",
      "neighbors": ["RU-KLU", "RU-RYA", "RU-SMO", "RU-TUL", "RU-TVE", "RU-VLA", "RU-YAR"]
    }
  ]
}
```

#### `GET /api/rooms/{code}`
Публичный снапшот комнаты (используется экраном проектора `/projector/:roomCode` и формой входа `/room/:roomCode`).
- **Response `200`:**
```json
{
  "room": "<RoomSnapshot>"
}
```

#### `POST /api/rooms/{code}/join`
Регистрация игрока без пароля (имя и фамилия).
- **Request:**
```json
{
  "first_name": "Иван",
  "last_name": "Петров"
}
```
- **Response `201`:**
```json
{
  "player": {
    "id": 10,
    "first_name": "Иван",
    "last_name": "Петров",
    "team_id": null,
    "correct_answers": 0,
    "session_token": "tok_9f8a7b..."
  },
  "room": "<RoomSnapshot>"
}
```

#### `GET /api/rooms/{code}/me`
Восстановление сессии игрока после перезагрузки страницы.
- **Header:** `X-Player-Token: <session_token>`
- **Response `200`:**
```json
{
  "player": {
    "id": 10,
    "first_name": "Иван",
    "last_name": "Петров",
    "team_id": 1,
    "correct_answers": 7
  },
  "room": "<RoomSnapshot>",
  "active_question": "<QuestionAssignedPayload | null>",
  "cooldown_seconds": 0,
  "cooldown_until": null
}
```

---

### 3.2 Админ-эндпоинты

Все админ-эндпоинты, кроме `/api/admin/login`, требуют заголовок:
`Authorization: Bearer <admin_token>`

#### `POST /api/admin/login`
Проверка пароля `ADMIN_PASSWORD` из `.env` и выдача подписанного токена.
- **Request:**
```json
{
  "password": "secret"
}
```
- **Response `200`:**
```json
{
  "token": "eyJhZG1pbiI6dHJ1ZX0...",
  "expires_in": 43200
}
```

#### `GET /api/admin/rooms`
Список созданных комнат (сортировка от новых к старым).
- **Response `200`:**
```json
{
  "rooms": [
    {
      "code": "A7K9P2",
      "status": "lobby",
      "team_count": 4,
      "max_players_per_team": 5,
      "scale_length": 3,
      "duration_seconds": 1200,
      "players_count": 12,
      "created_at": "2026-12-14T10:00:00.000Z"
    }
  ]
}
```

#### `POST /api/admin/rooms`
Создание новой игровой комнаты. Цвета и названия команд назначаются автоматически из контрастной палитры.
- **Request:**
```json
{
  "team_count": 4,
  "max_players_per_team": 5,
  "scale_length": 3,
  "duration_minutes": 20
}
```
- **Response `201`:**
```json
{
  "room": "<RoomSnapshot>",
  "join_path": "/room/A7K9P2",
  "projector_path": "/projector/A7K9P2"
}
```

#### `GET /api/admin/rooms/{code}`
Текущее состояние комнаты для админ-панели.
- **Response `200`:** `{ "room": "<RoomSnapshot>" }`

#### `DELETE /api/admin/rooms/{code}`
Удаляет комнату (в любом статусе), останавливает все её таймеры, очищает команды, игроков, регионы комнаты, события и историю использованных вопросов комнаты (общая таблица `questions` не затрагивается). Рассылает `room:deleted` в `room:{code}`.
- **Response `200`:**
```json
{
  "deleted": true,
  "code": "A7K9P2",
  "message": "Комната A7K9P2 удалена администратором"
}
```

#### `POST /api/admin/rooms/{code}/players/{player_id}/kick`
Исключает игрока из комнаты (без бана — игрок может заново зарегистрироваться). Удаляет его из команды, активного региона/дуэли и голосов, отправляет игроку `player_kicked`, отключает его от комнаты и рассылает `room:state` (+ `region:updated`, если он был в регионе).
- **Response `200`:**
```json
{
  "kicked": true,
  "player_id": 10,
  "room": "<RoomSnapshot>"
}
```

#### `POST /api/admin/rooms/{code}/start-selection`
Переводит комнату из `lobby` в `starting_selection`, помечает пустые команды как `is_eliminated = true`, включает таймер обсуждения 20 секунд. Рассылает `room:state`.
- **Response `200`:** `{ "room": "<RoomSnapshot>" }`

#### `POST /api/admin/rooms/{code}/start-game`
Фиксирует стартовые регионы для всех незафиксированных активных команд (по большинству валидных голосов → случайный среди лидеров → случайный валидный на BFS ≥ 2), переводит комнату в `playing`, запускает таймер игры (`duration_seconds`). Рассылает `room:state`.
- **Response `200`:** `{ "room": "<RoomSnapshot>" }`

#### `POST /api/admin/rooms/{code}/start-kaliningrad`
Запускает 60-секундный блиц «Калининград» (только в фазе `playing` и при `kaliningrad_status == "idle"`). Закрывает открытые обычные модалки без штрафа и рассылает `kaliningrad:started` + `room:state`.
- **Response `200`:** `{ "room": "<RoomSnapshot>" }`

#### `POST /api/admin/rooms/{code}/finish`
Досрочно завершает игру (из `starting_selection` или `playing` в `finished`), останавливает все таймеры, рассылает `game:finished`.
- **Response `200`:** `{ "room": "<RoomSnapshot>" }`

---

## 4. Общие JSON-структуры

### `<RoomSnapshot>`

```json
{
  "code": "A7K9P2",
  "status": "playing",
  "server_time": "2026-12-14T10:30:00.000Z",
  "config": {
    "team_count": 4,
    "max_players_per_team": 5,
    "scale_length": 3,
    "duration_seconds": 1200
  },
  "timers": {
    "selection_discussion_ends_at": null,
    "game_started_at": "2026-12-14T10:25:00.000Z",
    "game_ends_at": "2026-12-14T10:45:00.000Z",
    "kaliningrad_status": "idle",
    "kaliningrad_ends_at": null
  },
  "teams": [
    {
      "id": 1,
      "slot_index": 0,
      "name": "Красные",
      "color": "#EF4444",
      "start_region_id": "RU-MOW",
      "start_region_locked": true,
      "is_eliminated": false,
      "regions_count": 5,
      "regions_percent": 5.9,
      "players": [
        {
          "id": 10,
          "first_name": "Иван",
          "last_name": "Петров",
          "correct_answers": 7
        }
      ],
      "top_players": [
        {
          "id": 10,
          "first_name": "Иван",
          "last_name": "Петров",
          "correct_answers": 7
        }
      ]
    }
  ],
  "unassigned_players": [
    {
      "id": 12,
      "first_name": "Анна",
      "last_name": "Смирнова"
    }
  ],
  "regions": {
    "RU-MOS": {
      "owner_team_id": 1,
      "scale_team_id": 1,
      "scale_value": 2,
      "scale_cells": [1, 1, null],
      "is_locked": false,
      "duel": {
        "is_active": true,
        "teams": [1, 2],
        "attacker_team_id": 2,
        "slots": { "1": 1, "2": 2 }
      }
    }
  },
  "selection": {
    "voting_open": false,
    "blocked_region_ids": ["RU-KGD", "RU-MOW", "RU-MOS"],
    "votes_by_team": {
      "2": { "RU-SVE": [14, 15] }
    }
  },
  "events": [
    {
      "id": 42,
      "event_type": "region_captured",
      "message": "Команда «Красные» захватила Московскую область!",
      "payload": { "region_id": "RU-MOS", "team_id": 1 },
      "created_at": "2026-12-14T10:29:45.000Z"
    }
  ],
  "kaliningrad_result": null
}
```

> Примечание: в `<RoomSnapshot>` во время `kaliningrad_status == "active"` поле `kaliningrad_result` равно `null`, а индивидуальные очки команд в блице **не включаются** в публичный снапшот. После завершения блица (`kaliningrad_status == "finished"`) заполняется `kaliningrad_result`:
> ```json
> {
>   "winner_team_id": 1,
>   "scores": [
>     { "team_id": 1, "name": "Красные", "color": "#EF4444", "score": 14 },
>     { "team_id": 2, "name": "Синие", "color": "#3B82F6", "score": 11 }
>   ]
> }
> ```

### `<QuestionAssignedPayload>`

```json
{
  "attempt_id": "7f3c8e5b-1234-4a5b-9c8d-0123456789ab",
  "mode": "region",
  "region_id": "RU-TVE",
  "region_name": "Тверская область",
  "question": {
    "id": 101,
    "category": "history",
    "text": "Какой город является административным центром Тверской области?",
    "options": ["Тверь", "Ржев", "Торжок", "Вышний Волочёк"]
  },
  "expires_at": "2026-12-14T10:30:30.000Z",
  "duration_seconds": 30,
  "cooldown_seconds": 0,
  "cooldown_until": null,
  "server_time": "2026-12-14T10:30:00.000Z"
}
```

> Поле `correct_index` **никогда не отправляется** на клиент.

---

## 5. Socket.IO События

### 5.1 Клиент → Сервер

#### `room:join`
Подключение клиента к комнате.
```json
{
  "room_code": "A7K9P2",
  "role": "player",
  "player_token": "tok_9f8a7b...",
  "admin_token": null
}
```
- `role`: `"player" | "projector" | "admin"`.
- Сервер отвечает отправителю событием `room:state` (+ `question:assigned` или `kaliningrad:question`, если у игрока активен незавершённый вопрос, а при активном блице также `kaliningrad:team_score`).

#### `lobby:select_team`
Выбор, смена или выход из команды в фазе `lobby`.
```json
{
  "team_id": 2
}
```
- `team_id: null` — выход из текущей команды в `unassigned_players`.
- При успехе сервер рассылает `room:state` в `room:{code}` и обновляет подписку сокета на `room:{code}:team:{team_id}`.

#### `selection:vote`
Голосование за стартовый субъект в фазе `starting_selection` (после 20 с обсуждения).
```json
{
  "region_id": "RU-SVE"
}
```
- При успехе сервер рассылает `selection:updated` в `room:{code}`.

#### `region:enter`
Вход игрока в атаку или защиту субъекта в фазе `playing`.
```json
{
  "region_id": "RU-TVE"
}
```
- При успехе:
  - Отправителю отправляется `question:assigned`.
  - В `room:{code}` рассылается `region:updated` (обновлённые слоты/статус дуэли).

#### `region:leave`
Игрок закрыл окно вопроса по субъекту.
```json
{
  "region_id": "RU-TVE"
}
```
- Сервер освобождает слот игрока, снимает его 30-секундный таймер; **прогресс шкалы контроля не изменяется**. Если регион принадлежит команде игрока (`owner_team_id == team_id`), выход выполняется **без штрафа и без кулдауна**. Для нейтральных и чужих регионов на игрока накладывается 20-секундный штрафной кулдаун (`cooldown_until`), если у него был активный вопрос вне кулдауна (выданный вопрос остаётся в истории использованных). Если это был последний игрок атакующей команды — дуэль завершается, шкала остаётся в текущем состоянии.
- Отправителю отправляется `region:left` с полями `cooldown_seconds` / `cooldown_until`; в `room:{code}` рассылается `region:updated`.

#### `question:answer`
Отправка ответа на текущий вопрос по региону.
```json
{
  "attempt_id": "7f3c8e5b-1234-4a5b-9c8d-0123456789ab",
  "option_index": 0
}
```
- Сервер рассчитывает правильность и переход шкалы контроля:
  - Отправителю отправляется `question:result` (содержит `next_question` для мгновенного показа без пауз и пояснений).
  - В `room:{code}` рассылается `region:updated` (а при смене владельца или выбывании команды — обновлённый массив `teams` и событие в ленту).

#### `kaliningrad:enter`
Вход игрока активной команды в блиц «Калининград».
```json
{}
```
- Сервер отправляет отправителю `kaliningrad:question` и `kaliningrad:team_score`.

#### `kaliningrad:answer`
Ответ на вопрос в блице «Калининград».
```json
{
  "attempt_id": "8a2b1c...",
  "option_index": 2
}
```
- Сервер проверяет ответ:
  - Отправителю отправляется `kaliningrad:result` (с `next_question` для мгновенного продолжения).
  - В `room:{code}:team:{team_id}` (и ТОЛЬКО туда) при верном ответе рассылается `kaliningrad:team_score`.

#### `forfeit_question`
Принудительный зачёт текущего открытого вопроса как неверного при уходе игрока со страницы (`visibilitychange` / `pagehide`).
```json
{
  "attempt_id": "7f3c8e5b-1234-4a5b-9c8d-0123456789ab",
  "question_id": 42,
  "reason": "left_page"
}
```
- Идемпотентен: сервер проверяет, что `attempt_id` и/или `question_id` соответствуют текущему активному вопросу игрока, срок ответа не истёк и игрок не находится в штрафной паузе. Повторный вызов безопасно игнорируется.
- Применяется та же логика, что и для неверного ответа (вне дуэли шкала контроля не меняется, в дуэли сдвиг в пользу соперника; работает и в блице «Калининград»). В `question:result` / `kaliningrad:result` передаются `reason: "left_page"` и `forfeited: true`.

---

### 5.2 Сервер → Клиент

#### `room:state`
Полный `<RoomSnapshot>` (адресат: `room:{code}` или конкретный клиент).

#### `room:error`
Ошибка выполнения действия (адресат: конкретный клиент).
```json
{
  "code": "TEAM_SLOTS_FULL",
  "message": "От вашей команды уже отвечают 2 игрока по этому региону"
}
```

#### `room:deleted`
Уведомление об удалении комнаты администратором (адресат: `room:{code}`).
```json
{
  "code": "A7K9P2",
  "message": "Комната A7K9P2 удалена администратором"
}
```

#### `player_kicked`
Уведомление игроку об исключении из комнаты ведущим (адресат: конкретный клиент).
```json
{
  "player_id": 10,
  "room_code": "A7K9P2",
  "message": "Ведущий удалил вас из комнаты. Вы можете зарегистрироваться заново."
}
```

#### `selection:voting_opened`
Окончание 20-секундного таймера обсуждения (адресат: `room:{code}`).
```json
{
  "voting_open": true,
  "server_time": "2026-12-14T10:20:20.000Z"
}
```

#### `selection:updated`
Обновление голосов и/или фиксация стартового региона (адресат: `room:{code}`).
```json
{
  "votes_by_team": {
    "2": { "RU-SVE": [14, 15] }
  },
  "blocked_region_ids": ["RU-KGD", "RU-MOW", "RU-MOS", "RU-TVE"],
  "locked_event": {
    "team_id": 1,
    "region_id": "RU-MOW",
    "cleared_team_ids": [3]
  },
  "regions": { "...": "..." },
  "teams": [ "..." ],
  "event": {
    "id": 15,
    "event_type": "start_locked",
    "message": "Команда «Красные» выбрала стартовый регион: Москва",
    "created_at": "2026-12-14T10:20:35.000Z"
  }
}
```

#### `region:updated`
Изменение состояния региона, шкалы контроля или статуса дуэли (адресат: `room:{code}`).
```json
{
  "region_id": "RU-TVE",
  "region": {
    "owner_team_id": 1,
    "scale_team_id": 1,
    "scale_value": 3,
    "scale_cells": [1, 1, 1],
    "is_locked": false,
    "duel": {
      "is_active": false,
      "teams": [],
      "attacker_team_id": null,
      "slots": {}
    }
  },
  "captured": true,
  "captured_by_team_id": 1,
  "eliminated_team_id": null,
  "event": {
    "id": 43,
    "event_type": "region_captured",
    "message": "Команда «Красные» захватила Тверскую область!",
    "created_at": "2026-12-14T10:31:00.000Z"
  },
  "teams": [ "..." ]
}
```

#### `region:left`
Подтверждение выхода из окна вопроса и наложения штрафного кулдауна (адресат: конкретный клиент).
```json
{
  "region_id": "RU-TVE",
  "cooldown_seconds": 20,
  "cooldown_until": "2026-12-14T10:30:20.000Z",
  "server_time": "2026-12-14T10:30:00.000Z"
}
```

#### `region_access_lost`
Принудительный возврат игрока на карту **без штрафа и без кулдауна**, если после смены владельца другого региона у его команды не осталось ни одного граничащего региона с атакуемым субъектом (не затрагивает блиц «Калининград» `RU-KGD` и защиту собственных регионов). Шкала контроля атакуемого региона при этом не меняется (если команда не выбыла полностью).
```json
{
  "region_id": "RU-TVE",
  "region_name": "Тверская область",
  "reason": "border_lost",
  "message": "Ваша команда потеряла единственный граничащий регион — вы возвращены на карту без штрафа",
  "server_time": "2026-12-14T10:30:00.000Z"
}
```

#### `question:assigned`
Выдача вопроса игроку (адресат: конкретный клиент). Формат — `<QuestionAssignedPayload>`.

#### `question:result`
Результат ответа или истечения 30-секундного таймера (адресат: конкретный клиент). Пояснений и правильного ответа не содержит.
```json
{
  "attempt_id": "7f3c8e5b-1234-4a5b-9c8d-0123456789ab",
  "reason": "answered",
  "forfeited": false,
  "is_correct": true,
  "region_id": "RU-TVE",
  "scale_cells": [1, 1, null],
  "owner_team_id": null,
  "battle_ended": false,
  "battle_end_reason": null,
  "cooldown_seconds": 0,
  "cooldown_until": null,
  "server_time": "2026-12-14T10:30:00.000Z",
  "next_question": "<QuestionAssignedPayload | null>"
}
```
- `reason`: `"answered" | "timeout" | "left_page"`.
- `forfeited`: `true` при авто-неверном ответе из-за ухода со страницы (`reason: "left_page"`), иначе `false`.
- `battle_end_reason`: `null | "captured" | "lost" | "kaliningrad_started" | "game_finished" | "disconnected"`.

#### `kaliningrad:started`
Старт 60-секундного ивента «Калининград» (адресат: `room:{code}`).
```json
{
  "ends_at": "2026-12-14T10:36:00.000Z",
  "duration_seconds": 60,
  "server_time": "2026-12-14T10:35:00.000Z"
}
```

#### `kaliningrad:question`
Выдача вопроса блица игроку (адресат: конкретный клиент). Формат аналогичен `<QuestionAssignedPayload>` с `mode: "kaliningrad"`, `region_id: "RU-KGD"` и полем `own_team_score: number`.

#### `kaliningrad:result`
Результат ответа в блице (адресат: конкретный клиент).
```json
{
  "attempt_id": "8a2b1c...",
  "reason": "answered",
  "forfeited": false,
  "is_correct": true,
  "own_team_score": 5,
  "cooldown_seconds": 0,
  "cooldown_until": null,
  "server_time": "2026-12-14T10:35:15.000Z",
  "next_question": "<KaliningradQuestionPayload | null>"
}
```
- `reason`: `"answered" | "timeout" | "left_page"`.
- `forfeited`: `true` при уходе со страницы, иначе `false`.

#### `kaliningrad:team_score`
Обновление текущего счёта своей команды во время блица (адресат: **ТОЛЬКО** `room:{code}:team:{team_id}`).
```json
{
  "team_id": 1,
  "score": 5
}
```

#### `kaliningrad:ended`
Завершение блица «Калининград» и объявление итогов (адресат: `room:{code}`).
```json
{
  "winner_team_id": 1,
  "scores": [
    { "team_id": 1, "name": "Красные", "color": "#EF4444", "score": 14 },
    { "team_id": 2, "name": "Синие", "color": "#3B82F6", "score": 11 }
  ],
  "region": {
    "owner_team_id": 1,
    "scale_team_id": 1,
    "scale_value": 3,
    "scale_cells": [1, 1, 1],
    "is_locked": true,
    "duel": { "is_active": false, "teams": [], "attacker_team_id": null, "slots": {} }
  },
  "event": {
    "id": 50,
    "event_type": "kaliningrad_won",
    "message": "Команда «Красные» выиграла блиц и получила Калининградскую область навсегда!",
    "created_at": "2026-12-14T10:36:00.000Z"
  },
  "teams": [ "..." ]
}
```
- При счёте `0` у всех команд `winner_team_id` равен `null`, `region.owner_team_id = null`, `region.is_locked = true`.

#### `game:finished`
Окончание игры по таймеру или досрочно (адресат: `room:{code}`). Запускает финальную анимацию триколора РФ и показ двойного лидерборда.
```json
{
  "room": "<RoomSnapshot>",
  "leaderboard": {
    "finished_at": "2026-12-14T10:45:00.000Z",
    "teams": [
      {
        "rank": 1,
        "team_id": 1,
        "name": "Красные",
        "color": "#EF4444",
        "regions_count": 28,
        "regions_percent": 32.9,
        "is_eliminated": false,
        "top_players": [
          { "id": 10, "first_name": "Иван", "last_name": "Петров", "correct_answers": 24 }
        ]
      }
    ]
  }
}
```
