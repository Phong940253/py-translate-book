"""Login endpoints: the only place that hands out an identity cookie.

``guards.py`` decides what an identity may do; this module decides who is asking.
Passwords, sessions and the file live in ``pytb/users.py``.
"""

from __future__ import annotations

import os

from flask import Blueprint, g, jsonify, request

from pytb import users as user_store
from webui import guards, rate_limit

bp = Blueprint("auth", __name__)

_COOKIE_MAX_AGE = 30 * 86400


def _set_session(response, token: str):
    response.set_cookie(
        guards.AUTH_COOKIE,
        token,
        max_age=int(os.environ.get("PYTB_SESSION_DAYS", "") or 30) * 86400,
        httponly=True,
        samesite="Lax",
        secure=request.is_secure,
        path="/",
    )
    return response


def _clear_session(response):
    response.delete_cookie(guards.AUTH_COOKIE, path="/")
    return response


def _whoami() -> dict:
    return {
        "user": g.get("user"),
        "role": g.get("role") or user_store.READER,
        "lan": bool(g.get("lan")),
        "configured": user_store.configured(),
    }


@bp.get("/api/auth/me")
def api_auth_me():
    """What the SPA needs before it renders anything: role, name, setup state."""
    return jsonify(_whoami())


@bp.post("/api/auth/login")
def api_auth_login():
    who = g.get("client_addr") or request.remote_addr or "?"
    allowed, retry = rate_limit.hit("login", who)
    if not allowed:
        response = jsonify({
            "error": f"quá nhiều lần thử. Thử lại sau {retry} giây.",
            "retry_after": retry,
        })
        response.status_code = 429
        response.headers["Retry-After"] = str(retry)
        return response
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip()
    password = str(payload.get("password") or "")
    if not name or not password:
        return jsonify({"error": "cần tên đăng nhập và mật khẩu"}), 400
    user = user_store.authenticate(name, password)
    if not user:
        # One message for "no such user" and "wrong password": no account probing.
        return jsonify({"error": "sai tên đăng nhập hoặc mật khẩu"}), 401
    rate_limit.reset("login", who)  # a success clears the lockout for this address
    token = user_store.create_session(user["id"], request.headers.get("User-Agent", ""))
    response = jsonify({"user": user, "role": user["role"], "lan": bool(g.get("lan")), "configured": True})
    return _set_session(response, token)


@bp.post("/api/auth/logout")
def api_auth_logout():
    token = request.cookies.get(guards.AUTH_COOKIE) or ""
    if token:
        user_store.destroy_session(token)
    return _clear_session(jsonify({"ok": True}))


@bp.post("/api/auth/password")
def api_auth_password():
    """Change your own password. Every other session for the account ends."""
    current = g.get("user")
    if not current:
        return jsonify({"error": "cần đăng nhập để đổi mật khẩu", "login_required": True}), 401
    payload = request.get_json(silent=True) or {}
    old = str(payload.get("current") or "")
    new = str(payload.get("password") or "")
    if not user_store.authenticate(current["name"], old):
        return jsonify({"error": "mật khẩu hiện tại không đúng"}), 403
    try:
        user_store.set_password(current["id"], new)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    response = jsonify({"ok": True})
    # set_password cleared every session, including this one.
    return _clear_session(response)


@bp.get("/api/admin/users")
def api_admin_users():
    return jsonify({"users": user_store.list_users(), "configured": user_store.configured()})


@bp.post("/api/admin/users")
def api_admin_users_create():
    payload = request.get_json(silent=True) or {}
    try:
        user = user_store.create_user(
            str(payload.get("name") or ""),
            str(payload.get("password") or ""),
            str(payload.get("role") or user_store.READER),
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"user": user, "users": user_store.list_users()}), 201


@bp.delete("/api/admin/users/<user_id>")
def api_admin_users_delete(user_id: str):
    if user_id == (g.get("user") or {}).get("id"):
        return jsonify({"error": "không xoá được chính mình"}), 400
    if not user_store.delete_user(user_id):
        return jsonify({"error": "không tìm thấy người dùng"}), 404
    return jsonify({"users": user_store.list_users()})
