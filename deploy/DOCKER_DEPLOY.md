# Деплой «Гонка за регионами» на VPS через Dokploy (Docker Compose)

Проект полностью готов к развёртыванию в **Dokploy** (Docker Compose + встроенный Traefik с автоматическим HTTPS Let's Encrypt и поддержкой WebSocket).

> **Важно:** `backend` работает строго в **1 воркер** (`gunicorn --worker-class eventlet -w 1`), так как оперативное состояние комнат, слотов и блокировок (`RLock`) хранится в памяти процесса.

---

## Вариант А. Деплой через Dokploy (рекомендуется)

### 1. Подготовка папки для базы вопросов `game.db` на VPS

Чтобы готовая база вопросов не стиралась при пересборках и редеплоях из Git, разместите её в постоянной папке на хосте VPS:

```bash
# На VPS:
sudo mkdir -p /opt/region-race/instance
```

Скопируйте готовую `game.db` с локального ПК на VPS:

```bash
# С локального ПК:
scp backend/instance/game.db user@your-vps-ip:/opt/region-race/instance/game.db
```

Проверьте права на файл (процесс внутри контейнера `python:3.11-slim` работает от `root` и сможет читать/писать БД):

```bash
ls -lh /opt/region-race/instance/game.db
```

### 2. Создание Compose-сервиса в Dokploy

1. В панели Dokploy откройте проект → **Create Service → Compose**.
2. В **General → Provider** подключите Git-репозиторий проекта:
   - **Branch:** ваша ветка (например, `main`).
   - **Compose Path:** `./docker-compose.yml`.
3. Сохраните настройки.

### 3. Настройка переменных окружения (вкладка Environment)

В Dokploy откройте вкладку **Environment** сервиса Compose и задайте:

```dotenv
FLASK_ENV=production
SECRET_KEY=сгенерируйте-длинную-случайную-строку-минимум-32-символа
ADMIN_PASSWORD=надёжный-пароль-ведущего
CORS_ORIGINS=https://your-domain.ru
WRONG_ANSWER_COOLDOWN_SECONDS=20
GAME_DATA_DIR=/opt/region-race/instance

# Опционально, если планируете догенерировать вопросы с сервера:
DEEPSEEK_API_KEY=
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

> Файл `backend/.env` в репозитории не нужен — `docker-compose.yml` подключает его с `required: false` и берёт все значения из **Environment** Dokploy.

### 4. Подключение домена и HTTPS (вкладка Domains)

Порты `80` и `443` на сервере обслуживает встроенный **Traefik** Dokploy, поэтому в `docker-compose.yml` порт `80` сервиса `web` не публикуется на хост напрямую (используется `expose: ["80"]`).

1. В DNS вашего домена добавьте `A`-запись `your-domain.ru → IP вашего VPS`.
2. В Dokploy откройте вкладку **Domains → Add Domain**:
   - **Service Name:** `web`
   - **Host:** `your-domain.ru`
   - **Path:** `/`
   - **Container Port:** `80`
   - **HTTPS:** включено (`Let's Encrypt`)
3. Нажмите **Save**.

### 5. Деплой и проверка

1. Нажмите **Deploy** в Dokploy (Dokploy соберёт образы `backend` и `web`, дождётся `healthy` у `backend` и подключит `web` к Traefik).
2. Проверьте работу API и количество загруженных вопросов:
   ```bash
   curl -s https://your-domain.ru/api/health
   # Ожидаемый ответ: {"questions_count": ..., "status": "ok"}
   ```
3. Откройте `https://your-domain.ru/admin`, войдите с `ADMIN_PASSWORD`, создайте тестовую комнату и убедитесь, что индикатор в шапке показывает зелёный статус **Live** (WebSocket через Traefik → Nginx → Flask-SocketIO работает).

---

## Вариант Б. Запуск на обычном VPS без Dokploy

1. Скопируйте проект на VPS, перенесите `backend/instance/game.db` и заполните `backend/.env` (по шаблону `backend/.env.example`).
2. В `docker-compose.yml` раскомментируйте секцию `ports` у сервиса `web`:
   ```yaml
   ports:
     - "127.0.0.1:8080:80" # если спереди стоит свой Nginx + Certbot
     # или "80:80" для прямого HTTP
   ```
3. Запустите контейнеры:
   ```bash
   docker compose up -d --build
   curl -s http://127.0.0.1:8080/api/health
   ```

---

## Резервная копия базы вопросов на VPS

```bash
cp /opt/region-race/instance/game.db /opt/region-race/instance/game.db.bak.$(date +%Y%m%d_%H%M%S)
```
