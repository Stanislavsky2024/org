"""WSGI-точка входа для продакшена (gunicorn -k eventlet -w 1 wsgi:app)."""

import os
import sys

if sys.version_info < (3, 13) and os.getenv("SOCKETIO_ASYNC_MODE", "auto").lower() in ("auto", "eventlet"):
    try:
        import eventlet

        eventlet.monkey_patch()
    except Exception:
        pass

from app import create_app

app = create_app()
