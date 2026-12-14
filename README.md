# Битва за регионы: Культурный десант

Интерактивная командная викторина с захватом 82 регионов РФ (Москва, Санкт-Петербург и Севастополь объединены со своими областями/республикой) в реальном времени.

## Структура репозитория

- `backend/` — сервер на Flask + Flask-SocketIO + SQLAlchemy (авторитетная игровая логика, REST API, WebSocket, скрипты нормализации карты и генерации вопросов).
- `frontend/` — клиент на React 18 + Vite + Tailwind CSS + React Router + `socket.io-client`.
- `docs/PROTOCOL.md` — единый источник правды по REST API, Socket.IO событиям и игровым инвариантам.
- `deploy/nginx.conf` — пример конфигурации Nginx для деплоя на VPS с доменом и HTTPS.
- `assets/` — исходник карты `russia_raw.svg` и страница визуальной проверки `map_preview.html`.

## Локальный запуск (разработка)

### 1. Backend
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
pytest -v
python run.py
```

### 2. Frontend
```powershell
cd frontend
npm install
npm run dev
```
В dev-режиме Vite (`http://localhost:5173`) автоматически проксирует `/api` и `/socket.io` на Flask (`http://127.0.0.1:5000`).

### 3. Перегенерация карты и проверка превью
```powershell
python backend/scripts/normalize_svg.py
```
Откройте `assets/map_preview.html` в браузере, чтобы проверить ID, названия и соседей каждого из 82 регионов.

## Деплой на VPS (Ubuntu/Debian + Nginx + HTTPS)

1. Соберите фронтенд:
   ```bash
   cd frontend && npm ci && npm run build
   ```
   Готовая статика окажется в `frontend/dist`.
2. Настройте окружение бэкенда (рекомендуется Python 3.11 или 3.12 для `eventlet`):
   ```bash
   cd backend
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   # Укажите SECRET_KEY, ADMIN_PASSWORD, DATABASE_URL (PostgreSQL) и CORS_ORIGINS
   ```
3. Запустите бэкенд через Gunicorn (1 воркер `eventlet` без Redis или несколько воркеров при заданном `REDIS_URL`):
   ```bash
   gunicorn -k eventlet -w 1 -b 127.0.0.1:5000 wsgi:app
   ```
4. Подключите `deploy/nginx.conf` в `/etc/nginx/sites-available/`, замените `example.com` и путь к `frontend/dist`, получите SSL-сертификат через `certbot --nginx -d example.com` и перезапустите Nginx.
