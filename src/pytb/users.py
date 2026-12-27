"""Accounts and sessions for the WebUI: one small JSON file, no database.

The file is the source of truth (``var/cache/users.json``) and it is written
atomically, because a half-written file would lock the owner out of their own
library. Passwords are scrypt hashes; session ids are stored hashed, so reading
the file is not enough to impersonate anyone.

Nothing here knows about HTTP: ``webui/auth.py`` owns cookies, and ``guards.py``
decides what a role may do. Keeping the rules out of Flask means they can be
tested without a request.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from typing import Any

from . import paths
from .epub_utils import replace_with_retry

SESSION_DAYS_ENV = "PYTB_SESSION_DAYS"
DEFAULT_SESSION_DAYS = 30

#: scrypt cost. 2**14 with r=8/p=1 is ~16 MiB and ~40 ms: slow enough to make
#: guessing a password expensive, fast enough for a login form on a NAS.
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1

ROLES = ("owner", "reader")
OWNER = "owner"
READER = "reader"

#: Serialises every read-change-write of the file: two logins at once used to
#: save over each other, and one of the sessions was gone.
_LOCK = threading.RLock()
_READ_TRIES = 6


class UsersFileError(RuntimeError):
    """The accounts file exists but cannot be read, so it must not be rewritten."""


def users_path() -> str:
    return paths.USERS_PATH


def exists() -> bool:
    """Whether login has ever been set up.

    Without the file the app keeps its old behaviour (LAN-only, no accounts):
    an update must never lock the current user out of their own machine.
    """
    return os.path.isfile(users_path())


def configured() -> bool:
    """Login is set up: the file exists and holds at least one account."""
    return bool(load().get("users"))


def empty() -> dict:
    return {"version": 1, "users": {}, "sessions": {}}


def _read() -> dict:
    """The stored accounts; only a file that does not exist is an empty store.

    Windows refuses to open the file for the instant it is being swapped, so a
    refused read is retried before it counts as a failure.
    """
    for attempt in range(1, _READ_TRIES + 1):
        try:
            with open(users_path(), "r", encoding="utf-8") as handle:
                data = json.load(handle)
            break
        except FileNotFoundError:
            return empty()
        except ValueError as exc:
            raise UsersFileError(f"{users_path()} is damaged: {exc}") from exc
        except OSError as exc:
            if attempt == _READ_TRIES:
                raise UsersFileError(f"cannot read {users_path()}: {exc}") from exc
            time.sleep(0.02 * attempt)
    if not isinstance(data, dict):
        raise UsersFileError(f"{users_path()} is damaged: not an object")
    if not isinstance(data.get("users"), dict):
        data["users"] = {}
    if not isinstance(data.get("sessions"), dict):
        data["sessions"] = {}
    data.setdefault("version", 1)
    return data


def load() -> dict:
    """Accounts for *reading*: an unreadable file means nobody is logged in.

    Never save what this returns. Code that writes starts from ``_read()``,
    which fails instead of handing back an empty store: saving that one erased
    every account.
    """
    try:
        return _read()
    except UsersFileError as exc:
        logging.warning("Accounts: %s", exc)
        return empty()


def save(data: dict) -> None:
    path = users_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.part"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        replace_with_retry(tmp, path)
    except OSError:
        try:
            os.remove(tmp)      # it holds password hashes: leave no copy behind
        except OSError:
            pass
        raise


def _digest(password: str, salt: bytes, n: int, r: int, p: int) -> str:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32
    ).hex()


def hash_password(password: str) -> dict:
    salt = secrets.token_bytes(16)
    return {
        "algo": "scrypt",
        "salt": salt.hex(),
        "hash": _digest(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P),
        "n": SCRYPT_N,
        "r": SCRYPT_R,
        "p": SCRYPT_P,
    }


def verify_password(record: dict, password: str) -> bool:
    if not isinstance(record, dict) or not record.get("hash"):
        return False
    try:
        salt = bytes.fromhex(str(record.get("salt") or ""))
        expected = str(record["hash"])
        digest = _digest(
            password,
            salt,
            int(record.get("n") or SCRYPT_N),
            int(record.get("r") or SCRYPT_R),
            int(record.get("p") or SCRYPT_P),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def _now() -> int:
    return int(time.time())


def find_by_name(data: dict, name: str) -> dict | None:
    wanted = (name or "").strip().lower()
    if not wanted:
        return None
    for user in data.get("users", {}).values():
        if str(user.get("name", "")).strip().lower() == wanted:
            return user
    return None


def find_by_id(data: dict, user_id: str) -> dict | None:
    return data.get("users", {}).get(str(user_id))


def public_user(user: dict) -> dict:
    """What the browser is allowed to know about an account."""
    return {
        "id": user.get("id"),
        "name": user.get("name"),
        "role": user.get("role") or READER,
        "created_at": user.get("created_at"),
        "last_login": user.get("last_login"),
    }


def create_user(name: str, password: str, role: str = READER) -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("tên đăng nhập không được để trống")
    if len(password or "") < 6:
        raise ValueError("mật khẩu phải có ít nhất 6 ký tự")
    if role not in ROLES:
        raise ValueError("vai trò không hợp lệ")
    user = {
        "id": "u_" + secrets.token_hex(4),
        "name": name,
        "role": role,
        "pw": hash_password(password),
        "created_at": _now(),
        "last_login": None,
    }
    with _LOCK:
        data = _read()
        if find_by_name(data, name):
            raise ValueError("tên đăng nhập đã tồn tại")
        data["users"][user["id"]] = user
        save(data)
    return public_user(user)


def _drop_sessions(data: dict, user_id: str) -> None:
    for token, session in list(data["sessions"].items()):
        if session.get("user") == user_id:
            del data["sessions"][token]


def delete_user(user_id: str) -> bool:
    with _LOCK:
        data = _read()
        if not data["users"].pop(str(user_id), None):
            return False
        # A deleted account must not keep a working cookie behind.
        _drop_sessions(data, user_id)
        save(data)
    return True


def set_password(user_id: str, password: str) -> bool:
    if len(password or "") < 6:
        raise ValueError("mật khẩu phải có ít nhất 6 ký tự")
    hashed = hash_password(password)
    with _LOCK:
        data = _read()
        user = find_by_id(data, user_id)
        if not user:
            return False
        user["pw"] = hashed
        # Changing the password logs every other device out.
        _drop_sessions(data, user_id)
        save(data)
    return True


def authenticate(name: str, password: str) -> dict | None:
    # The slow hash runs outside the lock, so one login does not hold up others.
    user = find_by_name(_read(), name)
    if not user or not verify_password(user.get("pw") or {}, password or ""):
        return None
    with _LOCK:
        data = _read()
        current = find_by_id(data, user["id"])
        if not current or current.get("pw") != user.get("pw"):
            return None         # deleted or changed while we were hashing
        current["last_login"] = _now()
        save(data)
    return public_user(current)


def session_days() -> int:
    try:
        return max(1, int(os.environ.get(SESSION_DAYS_ENV, "") or DEFAULT_SESSION_DAYS))
    except ValueError:
        return DEFAULT_SESSION_DAYS


def _session_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(user_id: str, ua: str = "") -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    with _LOCK:
        data = _read()
        for key, session in list(data["sessions"].items()):
            if int(session.get("expires", 0) or 0) <= now:
                del data["sessions"][key]
        data["sessions"][_session_key(token)] = {
            "user": user_id,
            "created": now,
            "expires": now + session_days() * 86400,
            "ua": (ua or "")[:120],
        }
        save(data)
    return token


def session_user(token: str) -> dict | None:
    if not token:
        return None
    data = load()
    session = data["sessions"].get(_session_key(token))
    if not isinstance(session, dict):
        return None
    if int(session.get("expires", 0) or 0) <= _now():
        destroy_session(token)
        return None
    user = find_by_id(data, str(session.get("user")))
    return public_user(user) if user else None


def destroy_session(token: str) -> bool:
    if not token:
        return False
    with _LOCK:
        data = _read()
        if data["sessions"].pop(_session_key(token), None) is None:
            return False
        save(data)
    return True


def list_users() -> list[dict]:
    data = load()
    return [public_user(user) for user in data["users"].values()]


def ensure_owner(name: str, password: str) -> dict:
    """Create the owner account if the file has none (first-time setup)."""
    with _LOCK:
        for user in _read()["users"].values():
            if user.get("role") == OWNER:
                return public_user(user)
        return create_user(name, password, OWNER)
