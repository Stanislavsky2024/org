"""Авторизация администратора через подписанные токены itsdangerous."""

from __future__ import annotations

import hmac
from functools import wraps
from typing import Callable

from flask import current_app, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

ADMIN_SALT = "cultural-desant-admin-auth"


def _get_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=ADMIN_SALT)


def verify_admin_password(password: str) -> bool:
    expected = current_app.config.get("ADMIN_PASSWORD", "")
    if not expected or not isinstance(password, str):
        return False
    return hmac.compare_digest(password, expected)


def issue_admin_token() -> tuple[str, int]:
    max_age = int(current_app.config.get("ADMIN_TOKEN_MAX_AGE", 43200))
    token = _get_serializer().dumps({"role": "admin"})
    return token, max_age


def verify_admin_token(token: str | None) -> bool:
    if not token:
        return False
    max_age = int(current_app.config.get("ADMIN_TOKEN_MAX_AGE", 43200))
    try:
        data = _get_serializer().loads(token, max_age=max_age)
        return isinstance(data, dict) and data.get("role") == "admin"
    except (BadSignature, SignatureExpired):
        return False


def extract_bearer_token() -> str | None:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return None


def require_admin(fn: Callable) -> Callable:
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token = extract_bearer_token()
        if not verify_admin_token(token):
            return (
                jsonify(
                    {
                        "error": "UNAUTHORIZED",
                        "message": "Требуется авторизация администратора",
                    }
                ),
                401,
            )
        return fn(*args, **kwargs)

    return wrapper
