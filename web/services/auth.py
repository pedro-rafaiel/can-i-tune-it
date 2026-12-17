import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.parse
import urllib.request
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse

from web.db import get_conn

router = APIRouter(prefix="/api/auth", tags=["auth"])

SESSION_COOKIE = "citi_session"
STATE_COOKIE = "citi_oauth_state"
SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 dias
HTTP_HEADERS = {"User-Agent": "CanITuneIt/1.0 (https://canituneit.com.br)"}


def _load_dotenv_if_present():
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_dotenv_if_present()


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def _secret_key() -> bytes:
    secret = _env("SESSION_SECRET_KEY", "dev-insecure-secret-change-me")
    return secret.encode("utf-8")


def _base_url() -> str:
    return _env("APP_BASE_URL", "http://localhost:8000").rstrip("/")


def _safe_next_url(next_url: str | None) -> str:
    if not next_url or not next_url.startswith("/") or next_url.startswith("//"):
        return "/"
    return next_url


def _sign_payload(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_secret_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected = hmac.new(_secret_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if data.get("exp", 0) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def _http_post_form(url: str, data: dict) -> dict:
    encoded = urllib.parse.urlencode(data).encode("utf-8")
    headers = {**HTTP_HEADERS, "Content-Type": "application/x-www-form-urlencoded"}
    req = urllib.request.Request(url, data=encoded, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Falha ao obter token OAuth: {exc}")


def _http_get_json(url: str, bearer_token: str) -> dict:
    headers = {**HTTP_HEADERS, "Authorization": f"Bearer {bearer_token}"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Falha ao consultar perfil OAuth: {exc}")


def _make_unique_username(cur, base_name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.\-]", "", (base_name or "gamer").replace(" ", "_"))[:20]
    if len(clean) < 3:
        clean = "gamer"
    candidate = clean
    suffix = 1
    while True:
        cur.execute("SELECT 1 FROM users WHERE LOWER(username) = LOWER(%s) LIMIT 1", (candidate,))
        if not cur.fetchone():
            return candidate
        suffix += 1
        candidate = f"{clean[:18]}_{suffix}"


def _upsert_user(provider: str, provider_id: str, username: str, avatar_url: str | None) -> dict:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, provider, username, avatar_url, setup_photo_url, bio, needs_nick_setup, created_at
                FROM users
                WHERE provider = %s AND provider_id = %s
                LIMIT 1
                """,
                (provider, str(provider_id)),
            )
            existing = cur.fetchone()
            if existing:
                has_custom_avatar = bool(
                    existing.get("avatar_url") and str(existing["avatar_url"]).startswith("/static/uploads/")
                )
                next_avatar = existing["avatar_url"] if has_custom_avatar else (avatar_url or existing["avatar_url"])
                cur.execute(
                    """
                    UPDATE users
                    SET avatar_url = %s
                    WHERE id = %s
                    RETURNING id, provider, username, avatar_url, setup_photo_url, bio, needs_nick_setup, created_at
                    """,
                    (next_avatar, existing["id"]),
                )
                user = cur.fetchone()
            else:
                temp_name = _make_unique_username(cur, username)
                cur.execute(
                    """
                    INSERT INTO users (provider, provider_id, username, avatar_url, needs_nick_setup)
                    VALUES (%s, %s, %s, %s, TRUE)
                    RETURNING id, provider, username, avatar_url, setup_photo_url, bio, needs_nick_setup, created_at
                    """,
                    (provider, str(provider_id), temp_name, avatar_url),
                )
                user = cur.fetchone()
        conn.commit()
    return user


def get_current_user(request: Request) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    payload = _verify_token(token)
    if not payload or not payload.get("uid"):
        return None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, provider, username, avatar_url, setup_photo_url, bio, needs_nick_setup, created_at
            FROM users
            WHERE id = %s
            LIMIT 1
            """,
            (payload["uid"],),
        )
        return cur.fetchone()


def require_user(request: Request) -> dict:
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Faça login para realizar esta ação.")
    return user


def _start_oauth(auth_url: str, next_url: str, state: str) -> RedirectResponse:
    resp = RedirectResponse(url=auth_url, status_code=302)
    state_token = _sign_payload({
        "state": state,
        "next": _safe_next_url(next_url),
        "exp": int(time.time()) + 600,
    })
    resp.set_cookie(
        STATE_COOKIE,
        state_token,
        max_age=600,
        httponly=True,
        samesite="lax",
    )
    return resp


def _finish_oauth(request: Request, state: str, user: dict) -> RedirectResponse:
    saved_state = _verify_token(request.cookies.get(STATE_COOKIE))
    if not saved_state or not hmac.compare_digest(saved_state.get("state", ""), state or ""):
        raise HTTPException(status_code=400, detail="Estado OAuth inválido ou expirado. Tente novamente.")

    next_url = _safe_next_url(saved_state.get("next"))
    session_token = _sign_payload({
        "uid": user["id"],
        "exp": int(time.time()) + SESSION_MAX_AGE,
    })
    resp = RedirectResponse(url=next_url, status_code=302)
    resp.delete_cookie(STATE_COOKIE)
    resp.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    return resp


@router.get("/me")
def auth_me(request: Request):
    user = get_current_user(request)
    providers = {
        "discord": bool(_env("DISCORD_CLIENT_ID") and _env("DISCORD_CLIENT_SECRET")),
        "google": bool(_env("GOOGLE_CLIENT_ID") and _env("GOOGLE_CLIENT_SECRET")),
    }
    if not user:
        return {"authenticated": False, "user": None, "providers": providers}

    return {
        "authenticated": True,
        "user": {
            "id": user["id"],
            "provider": user["provider"],
            "username": user["username"],
            "avatar_url": user["avatar_url"],
            "setup_photo_url": user["setup_photo_url"],
            "bio": user["bio"],
            "needs_nick_setup": bool(user.get("needs_nick_setup")),
            "created_at": user["created_at"].isoformat() if user.get("created_at") else None,
        },
        "providers": providers,
    }


@router.post("/logout")
def auth_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# -------------------- DISCORD OAUTH2 --------------------

@router.get("/discord/login")
def discord_login(next: str = Query("/")):
    client_id = _env("DISCORD_CLIENT_ID")
    if not client_id or not _env("DISCORD_CLIENT_SECRET"):
        raise HTTPException(status_code=503, detail="Login com Discord não configurado no .env.")

    state = secrets.token_urlsafe(24)
    redirect_uri = f"{_base_url()}/api/auth/discord/callback"
    params = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "identify",
        "state": state,
    })
    return _start_oauth(f"https://discord.com/oauth2/authorize?{params}", next, state)


@router.get("/discord/callback")
def discord_callback(request: Request, code: str = "", state: str = ""):
    if not code:
        return RedirectResponse(url="/", status_code=302)

    redirect_uri = f"{_base_url()}/api/auth/discord/callback"
    token_data = _http_post_form(
        "https://discord.com/api/oauth2/token",
        {
            "client_id": _env("DISCORD_CLIENT_ID"),
            "client_secret": _env("DISCORD_CLIENT_SECRET"),
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        },
    )
    access_token = token_data.get("access_token")
    if not access_token:
        raise HTTPException(status_code=400, detail="Discord não retornou access_token.")

    profile = _http_get_json("https://discord.com/api/users/@me", access_token)
    discord_id = profile["id"]
    username = profile.get("global_name") or profile.get("username") or f"user_{discord_id[-4:]}"
    avatar_hash = profile.get("avatar")
    avatar_url = f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar_hash}.png?size=128" if avatar_hash else None

    user = _upsert_user("discord", discord_id, username, avatar_url)
    return _finish_oauth(request, state, user)


# -------------------- GOOGLE OAUTH2 --------------------

@router.get("/google/login")
def google_login(next: str = Query("/")):
    client_id = _env("GOOGLE_CLIENT_ID")
    if not client_id or not _env("GOOGLE_CLIENT_SECRET"):
        raise HTTPException(status_code=503, detail="Login com Google não configurado no .env.")

    state = secrets.token_urlsafe(24)
    redirect_uri = f"{_base_url()}/api/auth/google/callback"
    params = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid profile email",
        "state": state,
        "prompt": "select_account",
    })
    return _start_oauth(f"https://accounts.google.com/o/oauth2/v2/auth?{params}", next, state)


@router.get("/google/callback")
def google_callback(request: Request, code: str = "", state: str = ""):
    if not code:
        return RedirectResponse(url="/", status_code=302)

    redirect_uri = f"{_base_url()}/api/auth/google/callback"
    token_data = _http_post_form(
        "https://oauth2.googleapis.com/token",
        {
            "client_id": _env("GOOGLE_CLIENT_ID"),
            "client_secret": _env("GOOGLE_CLIENT_SECRET"),
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        },
    )
    access_token = token_data.get("access_token")
    if not access_token:
        raise HTTPException(status_code=400, detail="Google não retornou access_token.")

    profile = _http_get_json("https://www.googleapis.com/oauth2/v2/userinfo", access_token)
    google_id = profile["id"]
    username = profile.get("name") or (profile.get("email", "").split("@")[0]) or f"user_{google_id[-4:]}"
    avatar_url = profile.get("picture")

    user = _upsert_user("google", google_id, username, avatar_url)
    return _finish_oauth(request, state, user)
