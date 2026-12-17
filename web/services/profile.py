import base64
import re
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from psycopg2 import errors as pg_errors
from psycopg2.extras import Json
from pydantic import BaseModel, Field

from web.db import get_conn
from web.services.auth import get_current_user, require_user
from web.services.hardware_promo_bot import apply_affiliate_params

router = APIRouter(prefix="/api/profile", tags=["profile"])

STATIC_ROOT = Path(__file__).resolve().parents[1] / "static"
UPLOADS_DIR = STATIC_ROOT / "uploads" / "setups"
SPECS_UPLOADS_DIR = STATIC_ROOT / "uploads" / "specs"
GAMES_UPLOADS_DIR = STATIC_ROOT / "uploads" / "profile_games"
AVATARS_UPLOADS_DIR = STATIC_ROOT / "uploads" / "avatars"

for _d in (UPLOADS_DIR, SPECS_UPLOADS_DIR, GAMES_UPLOADS_DIR, AVATARS_UPLOADS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DATA_URL_RE = re.compile(r"^data:image/(jpeg|jpg|png|webp);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,24}$")

DEFAULT_THEME = {
    "bg": "#0e0e11",
    "card": "#18181d",
    "accent": "#f59e0b",
    "text": "#f4f4f5",
    "muted": "#a1a1aa",
    "border": "#2a2a33",
}


class SaveRigRequest(BaseModel):
    gpu_id: int | None = None
    cpu_id: int | None = None
    motherboard_id: int | None = None
    ram_sticks: int = Field(default=2, ge=1, le=8)
    ram_stick_gb: int = Field(default=8, ge=2, le=64)
    ram_type: str = Field(default="DDR4", max_length=16)
    is_dual_channel: bool = True
    has_ssd: bool = True
    is_laptop: bool = False


class UploadSetupPhotoRequest(BaseModel):
    image_data: str = Field(..., min_length=50)


class UpdateUsernameRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=24)


class UploadAvatarRequest(BaseModel):
    image_data: str = Field(..., min_length=50)


class ProfileThemeUpdateRequest(BaseModel):
    bg: str = DEFAULT_THEME["bg"]
    card: str = DEFAULT_THEME["card"]
    accent: str = DEFAULT_THEME["accent"]
    text: str = DEFAULT_THEME["text"]
    muted: str = DEFAULT_THEME["muted"]
    border: str = DEFAULT_THEME["border"]
    bio: str | None = Field(default=None, max_length=300)


class SetupItemRequest(BaseModel):
    category: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=160)
    notes: str | None = Field(default=None, max_length=280)
    price: float | None = Field(default=None, ge=0, le=999999)
    buy_url: str | None = None
    image_url: str | None = None
    image_data: str | None = None
    remove_image: bool = False
    sort_order: int = 0


class ProfileGameRequest(BaseModel):
    game_title: str = Field(..., min_length=1, max_length=140)
    game_slug: str | None = Field(default=None, max_length=140)
    status: str = Field(default="playing", pattern="^(playing|favorite|beaten|wishlist)$")
    fps_notes: str | None = Field(default=None, max_length=200)
    cover_url: str | None = None
    image_data: str | None = None
    remove_image: bool = False
    sort_order: int = 0


class WishlistCreateRequest(BaseModel):
    category: str = Field(..., min_length=2, max_length=30)
    target_name: str = Field(..., min_length=2, max_length=140)
    target_price: float | None = Field(default=None, ge=0, le=999999)
    priority: str = Field(default="medium", pattern="^(high|medium|low)$")
    notify_deals: bool = True


class WishlistUpdateRequest(BaseModel):
    notify_deals: bool | None = None
    priority: str | None = Field(default=None, pattern="^(high|medium|low)$")
    target_price: float | None = Field(default=None, ge=0, le=999999)
    target_name: str | None = Field(default=None, min_length=2, max_length=140)


def _save_base64_image(image_data: str, target_dir: Path, url_subpath: str, prefix: str, max_mb: int = 3) -> str:
    m = DATA_URL_RE.match(image_data.strip())
    if not m:
        raise HTTPException(status_code=400, detail="Formato inválido. Envie uma imagem JPG, PNG ou WebP.")

    ext = "jpg" if m.group(1).lower() in ("jpeg", "jpg") else m.group(1).lower()
    raw_bytes = base64.b64decode(m.group(2))
    if len(raw_bytes) > max_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Imagem muito grande (máximo {max_mb} MB).")

    filename = f"{prefix}_{uuid.uuid4().hex[:10]}.{ext}"
    (target_dir / filename).write_bytes(raw_bytes)
    return f"/static/uploads/{url_subpath}/{filename}"


def _delete_local_upload(url: str | None):
    if not url or not url.startswith("/static/uploads/"):
        return
    clean_rel = url.split("?")[0].removeprefix("/static/")
    file_path = (STATIC_ROOT / clean_rel).resolve()
    try:
        if STATIC_ROOT.resolve() in file_path.parents and file_path.is_file():
            file_path.unlink()
    except OSError:
        pass


def _sanitize_optional_url(url: str | None, monetize: bool = False) -> str | None:
    if not url or not url.strip():
        return None
    u = url.strip()
    if not u.startswith(("http://", "https://", "/static/")):
        raise HTTPException(status_code=400, detail="URL inválida. Use http:// ou https://.")
    if monetize and u.startswith(("http://", "https://")):
        u, _ = apply_affiliate_params(u)
    return u


def _create_social_notification(
    cur,
    recipient_user_id: int,
    kind: str,
    title: str,
    body: str,
    link: str,
):
    if not recipient_user_id:
        return
    try:
        cur.execute(
            """
            INSERT INTO notifications (user_id, kind, title, body, link, is_read)
            VALUES (%s, %s, %s, %s, %s, FALSE)
            """,
            (recipient_user_id, kind, title[:160], body[:280], link[:240]),
        )
    except Exception:
        try:
            cur.execute(
                """
                INSERT INTO notifications (user_id, kind, title, body, link)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (recipient_user_id, kind, title[:160], body[:280], link[:240]),
            )
        except Exception:
            pass


def _build_profile_payload(target_user_id: int, viewer_id: int | None) -> dict:
    vid = viewer_id or 0
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, provider, username, avatar_url, setup_photo_url, bio, profile_theme, created_at
            FROM users
            WHERE id = %s
            LIMIT 1
            """,
            (target_user_id,),
        )
        user = cur.fetchone()
        if not user:
            raise HTTPException(status_code=404, detail="Perfil não encontrado.")

        theme = {**DEFAULT_THEME, **(user.get("profile_theme") or {})}

        cur.execute(
            """
            SELECT
                ur.*,
                g.chipset AS gpu_name,
                c.name AS cpu_name,
                m.name AS motherboard_name
            FROM user_rigs ur
            LEFT JOIN gpus g ON g.id = ur.gpu_id
            LEFT JOIN cpus c ON c.id = ur.cpu_id
            LEFT JOIN motherboards m ON m.id = ur.motherboard_id
            WHERE ur.user_id = %s
            LIMIT 1
            """,
            (target_user_id,),
        )
        rig = cur.fetchone()

        cur.execute(
            """
            SELECT
                si.id, si.category, si.name, si.notes, si.image_url, si.price, si.buy_url, si.sort_order, si.created_at,
                (SELECT COUNT(*) FROM user_setup_item_likes l WHERE l.setup_item_id = si.id)::int AS likes_count,
                EXISTS(SELECT 1 FROM user_setup_item_likes l WHERE l.setup_item_id = si.id AND l.user_id = %s) AS user_liked
            FROM user_setup_items si
            WHERE si.user_id = %s
            ORDER BY si.sort_order ASC, si.id ASC
            """,
            (vid, target_user_id),
        )
        setup_items = cur.fetchall()
        for item in setup_items:
            if item["price"] is not None:
                item["price"] = float(item["price"])

        cur.execute(
            """
            SELECT id, game_title, game_slug, status, fps_notes, cover_url, sort_order, created_at
            FROM user_profile_games
            WHERE user_id = %s
            ORDER BY sort_order ASC, id DESC
            """,
            (target_user_id,),
        )
        games = cur.fetchall()

        cur.execute(
            """
            SELECT id, category, target_name, target_price, priority, notify_deals, created_at
            FROM user_wishlist
            WHERE user_id = %s
            ORDER BY
                CASE priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                created_at DESC
            """,
            (target_user_id,),
        )
        wishlist = cur.fetchall()
        for item in wishlist:
            if item["target_price"] is not None:
                item["target_price"] = float(item["target_price"])

        cur.execute(
            """
            SELECT
                fp.id,
                fp.game_slug,
                fp.title,
                fp.reported_fps,
                fp.resolution,
                fp.upscaler,
                fp.settings_json,
                fp.is_verified_log,
                fp.created_at,
                gm.title AS game_title,
                (SELECT COUNT(*) FROM forum_votes fv WHERE fv.post_id = fp.id)::int AS votes_count
            FROM forum_posts fp
            LEFT JOIN games gm ON gm.slug = fp.game_slug
            WHERE fp.user_id = %s AND fp.is_hidden = FALSE
            ORDER BY fp.created_at DESC
            LIMIT 20
            """,
            (target_user_id,),
        )
        posts = cur.fetchall()

        cur.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM user_follows WHERE following_id = %s)::int AS followers_count,
                (SELECT COUNT(*) FROM user_follows WHERE follower_id = %s)::int AS following_count,
                (SELECT COUNT(*) FROM user_follows f1
                 JOIN user_follows f2 ON f1.following_id = f2.follower_id AND f1.follower_id = f2.following_id
                 WHERE f1.follower_id = %s)::int AS friends_count,
                (SELECT COUNT(*) FROM user_profile_likes WHERE target_user_id = %s)::int AS profile_likes_count,
                EXISTS(SELECT 1 FROM user_follows WHERE follower_id = %s AND following_id = %s) AS viewer_follows,
                EXISTS(SELECT 1 FROM user_follows WHERE follower_id = %s AND following_id = %s) AS follows_viewer,
                EXISTS(SELECT 1 FROM user_profile_likes WHERE liker_id = %s AND target_user_id = %s) AS viewer_liked_profile
            """,
            (
                target_user_id, target_user_id, target_user_id, target_user_id,
                vid, target_user_id, target_user_id, vid, vid, target_user_id,
            ),
        )
        social = cur.fetchone()
        social["is_friend"] = bool(social["viewer_follows"] and social["follows_viewer"])

        cur.execute(
            """
            SELECT u.id, u.username, u.avatar_url, g.chipset AS gpu_name
            FROM user_follows f1
            JOIN user_follows f2 ON f1.following_id = f2.follower_id AND f1.follower_id = f2.following_id
            JOIN users u ON u.id = f1.following_id
            LEFT JOIN user_rigs ur ON ur.user_id = u.id
            LEFT JOIN gpus g ON g.id = ur.gpu_id
            WHERE f1.follower_id = %s AND u.is_banned = FALSE
            ORDER BY u.username ASC
            LIMIT 50
            """,
            (target_user_id,),
        )
        friends = cur.fetchall()

        cur.execute(
            """
            SELECT u.id, u.username, u.avatar_url, g.chipset AS gpu_name
            FROM user_follows f
            JOIN users u ON u.id = f.following_id
            LEFT JOIN user_rigs ur ON ur.user_id = u.id
            LEFT JOIN gpus g ON g.id = ur.gpu_id
            WHERE f.follower_id = %s AND u.is_banned = FALSE
            ORDER BY f.created_at DESC
            LIMIT 50
            """,
            (target_user_id,),
        )
        following = cur.fetchall()

        cur.execute(
            """
            SELECT u.id, u.username, u.avatar_url, g.chipset AS gpu_name
            FROM user_profile_likes pl
            JOIN users u ON u.id = pl.target_user_id
            LEFT JOIN user_rigs ur ON ur.user_id = u.id
            LEFT JOIN gpus g ON g.id = ur.gpu_id
            WHERE pl.liker_id = %s AND u.is_banned = FALSE
            ORDER BY pl.created_at DESC
            LIMIT 50
            """,
            (target_user_id,),
        )
        liked_profiles = cur.fetchall()

    verified_count = sum(1 for p in posts if p["is_verified_log"])

    return {
        "user": user,
        "theme": theme,
        "is_owner": bool(viewer_id and viewer_id == target_user_id),
        "rig": rig,
        "setup_items": setup_items,
        "games": games,
        "wishlist": wishlist,
        "posts": posts,
        "social": social,
        "friends": friends,
        "following": following,
        "liked_profiles": liked_profiles,
        "stats": {
            "verified_logs": verified_count,
            "forum_posts": len(posts),
            "wishlist_items": len(wishlist),
            "setup_items": len(setup_items),
            "games_count": len(games),
        },
    }


@router.get("/me")
def get_my_profile(request: Request):
    user = require_user(request)
    return _build_profile_payload(user["id"], user["id"])


@router.put("/username")
def update_username(payload: UpdateUsernameRequest, request: Request):
    user = require_user(request)
    new_name = payload.username.strip()

    if not USERNAME_RE.match(new_name):
        raise HTTPException(
            status_code=400,
            detail="O nick deve ter entre 3 e 24 caracteres (apenas letras, números, _, . ou - sem espaços).",
        )

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM users WHERE LOWER(username) = LOWER(%s) AND id <> %s LIMIT 1",
                (new_name, user["id"]),
            )
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="Esse nick já está em uso. Escolha outro.")

            try:
                cur.execute(
                    """
                    UPDATE users
                    SET username = %s, needs_nick_setup = FALSE
                    WHERE id = %s
                    RETURNING id, username, needs_nick_setup
                    """,
                    (new_name, user["id"]),
                )
                row = cur.fetchone()
            except pg_errors.UniqueViolation:
                conn.rollback()
                raise HTTPException(status_code=409, detail="Esse nick já está em uso. Escolha outro.")
        conn.commit()

    return {"ok": True, "username": row["username"], "needs_nick_setup": row["needs_nick_setup"]}


@router.post("/avatar")
def upload_avatar(payload: UploadAvatarRequest, request: Request):
    user = require_user(request)
    new_url = _save_base64_image(payload.image_data, AVATARS_UPLOADS_DIR, "avatars", f"av_{user['id']}", max_mb=3)
    new_url = f"{new_url}?v={int(time.time())}"

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT avatar_url FROM users WHERE id = %s", (user["id"],))
            old = cur.fetchone()
            cur.execute("UPDATE users SET avatar_url = %s WHERE id = %s", (new_url, user["id"]))
        conn.commit()

    if old and old.get("avatar_url"):
        _delete_local_upload(old["avatar_url"])

    return {"ok": True, "avatar_url": new_url}


@router.put("/theme")
def update_profile_theme(payload: ProfileThemeUpdateRequest, request: Request):
    user = require_user(request)
    raw = payload.model_dump()
    clean_theme = {}
    for key in DEFAULT_THEME:
        val = str(raw.get(key, "")).strip()
        if not HEX_COLOR_RE.match(val):
            raise HTTPException(status_code=400, detail=f"Cor inválida em '{key}'. Use #RRGGBB.")
        clean_theme[key] = val.lower()

    with get_conn() as conn:
        with conn.cursor() as cur:
            if payload.bio is not None:
                cur.execute(
                    "UPDATE users SET profile_theme = %s, bio = %s WHERE id = %s",
                    (Json(clean_theme), payload.bio.strip(), user["id"]),
                )
            else:
                cur.execute(
                    "UPDATE users SET profile_theme = %s WHERE id = %s",
                    (Json(clean_theme), user["id"]),
                )
        conn.commit()
    return {"ok": True, "theme": clean_theme}


@router.put("/rig")
def save_user_rig(payload: SaveRigRequest, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO user_rigs
                    (user_id, gpu_id, cpu_id, motherboard_id, ram_sticks, ram_stick_gb, ram_type, is_dual_channel, has_ssd, is_laptop, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (user_id) DO UPDATE SET
                    gpu_id = EXCLUDED.gpu_id,
                    cpu_id = EXCLUDED.cpu_id,
                    motherboard_id = EXCLUDED.motherboard_id,
                    ram_sticks = EXCLUDED.ram_sticks,
                    ram_stick_gb = EXCLUDED.ram_stick_gb,
                    ram_type = EXCLUDED.ram_type,
                    is_dual_channel = EXCLUDED.is_dual_channel,
                    has_ssd = EXCLUDED.has_ssd,
                    is_laptop = EXCLUDED.is_laptop,
                    updated_at = NOW()
                """,
                (
                    user["id"],
                    payload.gpu_id,
                    payload.cpu_id,
                    payload.motherboard_id,
                    payload.ram_sticks,
                    payload.ram_stick_gb,
                    payload.ram_type.upper(),
                    payload.is_dual_channel,
                    payload.has_ssd,
                    payload.is_laptop,
                ),
            )
        conn.commit()
    return {"ok": True}


@router.post("/setup-photo")
def upload_setup_photo(payload: UploadSetupPhotoRequest, request: Request):
    user = require_user(request)
    m = DATA_URL_RE.match(payload.image_data.strip())
    if not m:
        raise HTTPException(status_code=400, detail="Formato inválido. Envie uma imagem JPG, PNG ou WebP.")

    ext = "jpg" if m.group(1).lower() in ("jpeg", "jpg") else m.group(1).lower()
    raw_bytes = base64.b64decode(m.group(2))
    if len(raw_bytes) > 3 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Imagem muito grande (máximo 3 MB).")

    for old in UPLOADS_DIR.glob(f"user_{user['id']}.*"):
        try:
            old.unlink()
        except OSError:
            pass

    filename = f"user_{user['id']}.{ext}"
    (UPLOADS_DIR / filename).write_bytes(raw_bytes)
    photo_url = f"/static/uploads/setups/{filename}?v={int(time.time())}"

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET setup_photo_url = %s WHERE id = %s", (photo_url, user["id"]))
        conn.commit()

    return {"setup_photo_url": photo_url}


@router.post("/setup-items")
def add_setup_item(payload: SetupItemRequest, request: Request):
    user = require_user(request)
    buy_url = _sanitize_optional_url(payload.buy_url, monetize=True)

    if payload.image_data:
        image_url = _save_base64_image(payload.image_data, SPECS_UPLOADS_DIR, "specs", f"u{user['id']}")
    else:
        image_url = _sanitize_optional_url(payload.image_url, monetize=False)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO user_setup_items
                    (user_id, category, name, notes, image_url, price, buy_url, sort_order)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, category, name, notes, image_url, price, buy_url, sort_order, created_at
                """,
                (
                    user["id"],
                    payload.category.strip().upper(),
                    payload.name.strip(),
                    (payload.notes or "").strip() or None,
                    image_url,
                    payload.price,
                    buy_url,
                    payload.sort_order,
                ),
            )
            row = cur.fetchone()
        conn.commit()

    if row["price"] is not None:
        row["price"] = float(row["price"])
    return row


@router.put("/setup-items/{item_id}")
def update_setup_item(item_id: int, payload: SetupItemRequest, request: Request):
    user = require_user(request)
    buy_url = _sanitize_optional_url(payload.buy_url, monetize=True)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT image_url FROM user_setup_items WHERE id = %s AND user_id = %s",
                (item_id, user["id"]),
            )
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Peça não encontrada.")

            old_image = existing["image_url"]
            if payload.remove_image:
                new_image = None
                _delete_local_upload(old_image)
            elif payload.image_data:
                new_image = _save_base64_image(payload.image_data, SPECS_UPLOADS_DIR, "specs", f"u{user['id']}")
                _delete_local_upload(old_image)
            elif payload.image_url is not None:
                new_image = _sanitize_optional_url(payload.image_url, monetize=False)
            else:
                new_image = old_image

            cur.execute(
                """
                UPDATE user_setup_items
                SET category = %s, name = %s, notes = %s, image_url = %s,
                    price = %s, buy_url = %s, sort_order = %s
                WHERE id = %s AND user_id = %s
                RETURNING id, category, name, notes, image_url, price, buy_url, sort_order, created_at
                """,
                (
                    payload.category.strip().upper(),
                    payload.name.strip(),
                    (payload.notes or "").strip() or None,
                    new_image,
                    payload.price,
                    buy_url,
                    payload.sort_order,
                    item_id,
                    user["id"],
                ),
            )
            row = cur.fetchone()
        conn.commit()

    if row["price"] is not None:
        row["price"] = float(row["price"])
    return row


@router.delete("/setup-items/{item_id}")
def delete_setup_item(item_id: int, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM user_setup_items WHERE id = %s AND user_id = %s RETURNING image_url",
                (item_id, user["id"]),
            )
            deleted = cur.fetchone()
            if not deleted:
                raise HTTPException(status_code=404, detail="Peça não encontrada.")
        conn.commit()
    _delete_local_upload(deleted["image_url"])
    return {"ok": True}


@router.post("/setup-items/{item_id}/like")
def toggle_setup_item_like(item_id: int, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, user_id, name, category FROM user_setup_items WHERE id = %s LIMIT 1",
                (item_id,),
            )
            spec = cur.fetchone()
            if not spec:
                raise HTTPException(status_code=404, detail="Peça não encontrada.")

            cur.execute(
                "DELETE FROM user_setup_item_likes WHERE user_id = %s AND setup_item_id = %s RETURNING setup_item_id",
                (user["id"], item_id),
            )
            if cur.fetchone():
                liked = False
            else:
                cur.execute(
                    "INSERT INTO user_setup_item_likes (user_id, setup_item_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (user["id"], item_id),
                )
                liked = True
                if int(spec["user_id"]) != int(user["id"]):
                    _create_social_notification(
                        cur=cur,
                        recipient_user_id=int(spec["user_id"]),
                        kind="spec_like",
                        title=f"{user['username']} curtiu sua peça",
                        body=f"{spec['category']}: {spec['name']}",
                        link=f"/profile?id={spec['user_id']}",
                    )

            cur.execute("SELECT COUNT(*)::int AS total FROM user_setup_item_likes WHERE setup_item_id = %s", (item_id,))
            total = cur.fetchone()["total"]
        conn.commit()
    return {"liked": liked, "likes_count": total}


@router.post("/games")
def add_profile_game(payload: ProfileGameRequest, request: Request):
    user = require_user(request)
    if payload.image_data:
        cover_url = _save_base64_image(payload.image_data, GAMES_UPLOADS_DIR, "profile_games", f"u{user['id']}")
    else:
        cover_url = _sanitize_optional_url(payload.cover_url, monetize=False)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO user_profile_games
                    (user_id, game_title, game_slug, status, fps_notes, cover_url, sort_order)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, game_title, game_slug, status, fps_notes, cover_url, sort_order, created_at
                """,
                (
                    user["id"],
                    payload.game_title.strip(),
                    (payload.game_slug or "").strip() or None,
                    payload.status,
                    (payload.fps_notes or "").strip() or None,
                    cover_url,
                    payload.sort_order,
                ),
            )
            row = cur.fetchone()
        conn.commit()
    return row


@router.put("/games/{game_id}")
def update_profile_game(game_id: int, payload: ProfileGameRequest, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT cover_url FROM user_profile_games WHERE id = %s AND user_id = %s",
                (game_id, user["id"]),
            )
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Jogo não encontrado.")

            old_cover = existing["cover_url"]
            if payload.remove_image:
                new_cover = None
                _delete_local_upload(old_cover)
            elif payload.image_data:
                new_cover = _save_base64_image(payload.image_data, GAMES_UPLOADS_DIR, "profile_games", f"u{user['id']}")
                _delete_local_upload(old_cover)
            elif payload.cover_url is not None:
                new_cover = _sanitize_optional_url(payload.cover_url, monetize=False)
            else:
                new_cover = old_cover

            cur.execute(
                """
                UPDATE user_profile_games
                SET game_title = %s, game_slug = %s, status = %s,
                    fps_notes = %s, cover_url = %s, sort_order = %s
                WHERE id = %s AND user_id = %s
                RETURNING id, game_title, game_slug, status, fps_notes, cover_url, sort_order, created_at
                """,
                (
                    payload.game_title.strip(),
                    (payload.game_slug or "").strip() or None,
                    payload.status,
                    (payload.fps_notes or "").strip() or None,
                    new_cover,
                    payload.sort_order,
                    game_id,
                    user["id"],
                ),
            )
            row = cur.fetchone()
        conn.commit()
    return row


@router.delete("/games/{game_id}")
def delete_profile_game(game_id: int, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM user_profile_games WHERE id = %s AND user_id = %s RETURNING cover_url",
                (game_id, user["id"]),
            )
            deleted = cur.fetchone()
            if not deleted:
                raise HTTPException(status_code=404, detail="Jogo não encontrado.")
        conn.commit()
    _delete_local_upload(deleted["cover_url"])
    return {"ok": True}


@router.post("/wishlist")
def add_wishlist_item(payload: WishlistCreateRequest, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO user_wishlist (user_id, category, target_name, target_price, priority, notify_deals)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, category, target_name, target_price, priority, notify_deals, created_at
                """,
                (
                    user["id"],
                    payload.category.strip().upper(),
                    payload.target_name.strip(),
                    payload.target_price,
                    payload.priority,
                    payload.notify_deals,
                ),
            )
            row = cur.fetchone()
        conn.commit()

    if row["target_price"] is not None:
        row["target_price"] = float(row["target_price"])
    return row


@router.patch("/wishlist/{item_id}")
def update_wishlist_item(item_id: int, payload: WishlistUpdateRequest, request: Request):
    user = require_user(request)
    updates = []
    params = []

    if payload.notify_deals is not None:
        updates.append("notify_deals = %s")
        params.append(payload.notify_deals)
    if payload.priority is not None:
        updates.append("priority = %s")
        params.append(payload.priority)
    if payload.target_price is not None:
        updates.append("target_price = %s")
        params.append(payload.target_price)
    if payload.target_name is not None:
        updates.append("target_name = %s")
        params.append(payload.target_name.strip())

    if not updates:
        return {"ok": True}

    params.extend([item_id, user["id"]])
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE user_wishlist SET {', '.join(updates)} WHERE id = %s AND user_id = %s RETURNING id",
                params,
            )
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Item não encontrado.")
        conn.commit()
    return {"ok": True}


@router.delete("/wishlist/{item_id}")
def delete_wishlist_item(item_id: int, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM user_wishlist WHERE id = %s AND user_id = %s RETURNING id",
                (item_id, user["id"]),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Item não encontrado.")
        conn.commit()
    return {"ok": True}


@router.post("/{target_user_id}/follow")
def toggle_follow(target_user_id: int, request: Request):
    user = require_user(request)
    if user["id"] == target_user_id:
        raise HTTPException(status_code=400, detail="Você não pode seguir a si mesmo.")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, username FROM users WHERE id = %s LIMIT 1", (target_user_id,))
            target_user = cur.fetchone()
            if not target_user:
                raise HTTPException(status_code=404, detail="Usuário não encontrado.")

            cur.execute(
                "DELETE FROM user_follows WHERE follower_id = %s AND following_id = %s RETURNING following_id",
                (user["id"], target_user_id),
            )
            if cur.fetchone():
                following = False
                follows_back = False
            else:
                cur.execute(
                    "INSERT INTO user_follows (follower_id, following_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (user["id"], target_user_id),
                )
                following = True

                cur.execute(
                    "SELECT EXISTS(SELECT 1 FROM user_follows WHERE follower_id = %s AND following_id = %s) AS back",
                    (target_user_id, user["id"]),
                )
                follows_back = bool(cur.fetchone()["back"])

                if follows_back:
                    _create_social_notification(
                        cur=cur,
                        recipient_user_id=target_user_id,
                        kind="friend",
                        title=f"Você e {user['username']} agora são amigos!",
                        body="Vocês se seguem mutuamente no Can I Tune It?.",
                        link=f"/profile?id={user['id']}",
                    )
                    _create_social_notification(
                        cur=cur,
                        recipient_user_id=user["id"],
                        kind="friend",
                        title=f"Você e {target_user['username']} agora são amigos!",
                        body="Vocês se seguem mutuamente no Can I Tune It?.",
                        link=f"/profile?id={target_user_id}",
                    )
                else:
                    _create_social_notification(
                        cur=cur,
                        recipient_user_id=target_user_id,
                        kind="follow",
                        title=f"{user['username']} começou a seguir você",
                        body="Siga de volta para virarem amigos!",
                        link=f"/profile?id={user['id']}",
                    )

            cur.execute("SELECT COUNT(*)::int AS total FROM user_follows WHERE following_id = %s", (target_user_id,))
            followers_count = cur.fetchone()["total"]
        conn.commit()

    return {
        "following": following,
        "is_friend": bool(following and follows_back),
        "followers_count": followers_count,
    }


@router.post("/{target_user_id}/like")
def toggle_profile_like(target_user_id: int, request: Request):
    user = require_user(request)
    if user["id"] == target_user_id:
        raise HTTPException(status_code=400, detail="Você não pode curtir o próprio perfil.")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE id = %s LIMIT 1", (target_user_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Usuário não encontrado.")

            cur.execute(
                "DELETE FROM user_profile_likes WHERE liker_id = %s AND target_user_id = %s RETURNING target_user_id",
                (user["id"], target_user_id),
            )
            if cur.fetchone():
                liked = False
            else:
                cur.execute(
                    "INSERT INTO user_profile_likes (liker_id, target_user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (user["id"], target_user_id),
                )
                liked = True
                _create_social_notification(
                    cur=cur,
                    recipient_user_id=target_user_id,
                    kind="profile_like",
                    title=f"{user['username']} curtiu seu perfil",
                    body="Veja quem curtiu seu setup e perfil.",
                    link=f"/profile?id={user['id']}",
                )

            cur.execute(
                "SELECT COUNT(*)::int AS total FROM user_profile_likes WHERE target_user_id = %s",
                (target_user_id,),
            )
            likes_count = cur.fetchone()["total"]
        conn.commit()

    return {"liked": liked, "likes_count": likes_count}


@router.get("/{user_id}")
def get_public_profile(user_id: int, request: Request):
    viewer = get_current_user(request)
    return _build_profile_payload(user_id, viewer["id"] if viewer else None)
