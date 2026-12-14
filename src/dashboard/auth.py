"""Login for the dashboard: users file, password hashing and signed session cookies.

Scope: the web dashboard only (pages, ``/api/dashboard|events|range|stores|reports``,
site mappings). ``/api/v1`` (JWT clients) and ``/ops`` have their own auth.

Users live in ``.secrets/dashboard-users.json`` (gitignored) with PBKDF2-SHA256
password hashes - never plaintext. The session is a signed JWT in an HttpOnly,
SameSite=Lax cookie; removing a user invalidates their session immediately.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from src.config.settings import PROJECT_ROOT

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
USERS_PATH = PROJECT_ROOT / ".secrets" / "dashboard-users.json"
SESSION_KEY_PATH = PROJECT_ROOT / ".secrets" / "dashboard-session.key"

COOKIE_NAME = "kmx_session"
MIN_PASSWORD_LENGTH = 8

_HASH_SCHEME = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 600_000
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MAX_FAILED_LOGINS = 5
_LOCKOUT_SECONDS = 300

_LOCK = threading.Lock()
_FAILURES: dict[str, list[float]] = {}


class AuthError(ValueError):
    """Invalid user input (email / name / password)."""


# --------------------------------------------------------------------------- hashing


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS
    )
    return "$".join(
        [
            _HASH_SCHEME,
            str(_PBKDF2_ITERATIONS),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        ]
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_b64, hash_b64 = stored.split("$")
        if scheme != _HASH_SCHEME:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """Burned on unknown emails so a miss takes as long as a wrong password."""
    return hash_password("not-a-real-password")


# --------------------------------------------------------------------------- users


def _normalize_email(email: str) -> str:
    cleaned = (email or "").strip().lower()
    if not _EMAIL.match(cleaned) or len(cleaned) > 254:
        raise AuthError("Enter a valid email address.")
    return cleaned


def _read_users() -> list[dict[str, Any]]:
    path = USERS_PATH
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AuthError(f"Could not read {path.name}: {exc}") from exc
    users = raw.get("users") if isinstance(raw, dict) else None
    if not isinstance(users, list):
        return []
    return [u for u in users if isinstance(u, dict) and u.get("email")]


def _write_users(users: list[dict[str, Any]]) -> None:
    path = USERS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"users": users}, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _public(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "email": user["email"],
        "name": user.get("name") or user["email"],
        "phone": user.get("phone") or "",
        "created_at": user.get("created_at"),
    }


def list_users() -> list[dict[str, Any]]:
    with _LOCK:
        return [_public(u) for u in _read_users()]


def _normalize_phone(phone: str | None) -> str:
    cleaned = re.sub(r"[\s\-()]", "", phone or "")
    if not cleaned:
        return ""
    if not re.fullmatch(r"\+?\d{7,15}", cleaned):
        raise AuthError("phone must be 7-15 digits (optional leading +).")
    return cleaned


def add_user(
    email: str, name: str, password: str, phone: str | None = None
) -> dict[str, Any]:
    """Create the user, or reset name/phone/password if the email already exists."""
    cleaned_email = _normalize_email(email)
    cleaned_phone = _normalize_phone(phone)
    cleaned_name = (name or "").strip()
    if not cleaned_name:
        raise AuthError("name is required.")
    if len(cleaned_name) > 100:
        raise AuthError("name must be at most 100 characters.")
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise AuthError(f"password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 256:
        raise AuthError("password must be at most 256 characters.")

    record = {
        "email": cleaned_email,
        "name": cleaned_name,
        "phone": cleaned_phone,
        "password_hash": hash_password(password),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with _LOCK:
        users = _read_users()
        for index, existing in enumerate(users):
            if existing["email"].lower() == cleaned_email:
                record["created_at"] = existing.get("created_at") or record["created_at"]
                users[index] = record
                break
        else:
            users.append(record)
        _write_users(users)
    return _public(record)


def remove_user(email: str) -> bool:
    cleaned_email = _normalize_email(email)
    with _LOCK:
        users = _read_users()
        kept = [u for u in users if u["email"].lower() != cleaned_email]
        if len(kept) == len(users):
            return False
        _write_users(kept)
    return True


def _find_user(email: str) -> dict[str, Any] | None:
    wanted = (email or "").strip().lower()
    for user in _read_users():
        if user["email"].lower() == wanted:
            return user
    return None


def authenticate(email: str, password: str) -> dict[str, Any] | None:
    try:
        user = _find_user(email)
    except AuthError:
        user = None
    stored = (user or {}).get("password_hash") or _dummy_hash()
    ok = verify_password(password or "", stored)
    return _public(user) if (user and ok) else None


# --------------------------------------------------------------------------- throttle


def login_key(request: Request, email: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}|{(email or '').strip().lower()}"


def is_locked_out(key: str) -> bool:
    now = time.monotonic()
    with _LOCK:
        recent = [t for t in _FAILURES.get(key, []) if now - t < _LOCKOUT_SECONDS]
        _FAILURES[key] = recent
        return len(recent) >= _MAX_FAILED_LOGINS


def record_failure(key: str) -> None:
    with _LOCK:
        _FAILURES.setdefault(key, []).append(time.monotonic())


def clear_failures(key: str) -> None:
    with _LOCK:
        _FAILURES.pop(key, None)


# --------------------------------------------------------------------------- session


def session_ttl_seconds() -> int:
    try:
        hours = float(os.getenv("DASHBOARD_SESSION_HOURS", "12"))
    except ValueError:
        hours = 12.0
    return int(max(hours, 0.1) * 3600)


def cookie_secure() -> bool:
    return os.getenv("DASHBOARD_COOKIE_SECURE", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


@lru_cache(maxsize=8)
def _secret_from_file(path_str: str) -> str:
    path = Path(path_str)
    if path.is_file():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_urlsafe(48)
    path.write_text(value + "\n", encoding="utf-8")
    return value


def _session_secret() -> str:
    configured = os.getenv("DASHBOARD_SESSION_SECRET", "").strip()
    if len(configured) >= 32:
        return configured
    return _secret_from_file(str(SESSION_KEY_PATH))


def create_session_token(user: dict[str, Any]) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": user["email"],
            "typ": "dashboard",
            "iat": now,
            "exp": now + session_ttl_seconds(),
        },
        _session_secret(),
        algorithm="HS256",
    )


def current_user(request: Request) -> dict[str, Any] | None:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    try:
        claims = jwt.decode(
            token,
            _session_secret(),
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return None
    if claims.get("typ") != "dashboard":
        return None
    try:
        with _LOCK:
            user = _find_user(str(claims["sub"]))
    except AuthError:
        return None
    return _public(user) if user else None


# --------------------------------------------------------------------------- FastAPI


def safe_next(value: str | None) -> str:
    """Only same-site absolute paths; anything else falls back to the home page."""
    if not value or not value.startswith("/") or value.startswith(("//", "/\\")):
        return "/"
    if value.startswith("/login") or "\n" in value or "\r" in value:
        return "/"
    return value


def require_user_api(request: Request) -> dict[str, Any]:
    user = current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Please sign in to continue.")
    return user


def require_user_page(request: Request) -> dict[str, Any]:
    user = current_user(request)
    if user is None:
        target = request.url.path
        if request.url.query:
            target += f"?{request.url.query}"
        raise HTTPException(
            status_code=307,
            detail="Login required",
            headers={"Location": f"/login?next={quote(safe_next(target), safe='')}"},
        )
    return user


def html_page(path: Path) -> FileResponse:
    """Serve a page so the browser always revalidates it (no stale shells)."""
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


# --------------------------------------------------------------------------- routes

router = APIRouter()


class LoginBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)
    next: str | None = Field(default=None, max_length=2048)


@router.get("/login")
def login_page(request: Request):
    if current_user(request) is not None:
        return RedirectResponse(
            safe_next(request.query_params.get("next")), status_code=303
        )
    return html_page(STATIC_DIR / "login.html")


@router.post("/api/auth/login")
def api_login(body: LoginBody, request: Request):
    key = login_key(request, body.email)
    if is_locked_out(key):
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please wait a few minutes and try again.",
        )

    user = authenticate(body.email, body.password)
    if user is None:
        record_failure(key)
        if not list_users():
            logger.warning(
                "Dashboard login failed: no users configured. "
                "Create one with: py -m src.main dashboard-user add"
            )
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    clear_failures(key)
    response = JSONResponse({"user": user, "next": safe_next(body.next)})
    response.set_cookie(
        COOKIE_NAME,
        create_session_token(user),
        max_age=session_ttl_seconds(),
        httponly=True,
        samesite="lax",
        secure=cookie_secure(),
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/api/auth/logout")
def api_logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME, path="/")
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/api/auth/me")
def api_me(user: dict = Depends(require_user_api)):
    return {"user": user}
