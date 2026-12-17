import base64
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from psycopg2.extras import Json

from web.db import get_conn
from web.services.auth import get_current_user, require_user
from web.services.hardware_promo_bot import apply_ml_affiliate_params
from web.services.notifications import notify_post_comment, notify_promo_matches

router = APIRouter(prefix="/api/forum", tags=["forum"])

POST_UPLOADS_DIR = Path(__file__).resolve().parents[1] / "static" / "uploads" / "posts"
POST_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

DATA_URL_RE = re.compile(r"^data:image/(jpeg|jpg|png|webp);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)

MAX_POSTS_PER_HOUR = 5
MAX_COMMENTS_PER_HOUR = 20

BLOCKED_SPAM_PATTERNS = (
    r"\b(?:tigrinho|fortune\s*tiger|cassino\s*online|bet365|blaze\.com)\b",
    r"\b(?:compre\s+seguidores|renda\s+extra\s+garantida|pix\s+multiplicador)\b",
    r"\b(?:crack\s+download|fitgirl\-repacks|skidrow|piratebay)\b",
)

_HW_STOPWORDS = {
    "de", "da", "do", "das", "dos", "para", "com", "sem", "em",
    "placa", "video", "processador", "memoria", "ram", "fonte", "monitor",
}


class LinkPreviewRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=1000)


class CreatePostRequest(BaseModel):
    post_type: str = Field(default="tuning", pattern="^(tuning|promo|question|general)$")
    promo_kind: str | None = Field(default=None, pattern="^(hardware|game)$")
    title: str = Field(..., min_length=4, max_length=180)
    body: str = Field(..., min_length=4, max_length=6000)
    game_slug: str | None = None
    gpu_id: int | None = None
    reported_fps: int | None = Field(default=None, ge=1, le=999)
    resolution: str | None = Field(default=None, max_length=20)
    upscaler: str | None = Field(default=None, max_length=40)
    settings_json: dict | None = None
    is_verified_log: bool = False
    log_filename: str | None = None
    log_content: str | None = None
    image_data: str | None = None
    promo_url: str | None = Field(default=None, max_length=1000)
    promo_price: float | None = Field(default=None, ge=0, le=999999)
    promo_store: str | None = Field(default=None, max_length=80)
    link_preview_json: dict | None = None


class CreateCommentRequest(BaseModel):
    body: str = Field(..., min_length=2, max_length=2000)


class ReportPostRequest(BaseModel):
    reason: str = Field(..., pattern="^(spam|link_suspeito|ofensa|fora_do_topico|outro)$")
    details: str | None = Field(default=None, max_length=400)


class ModeratePostRequest(BaseModel):
    is_hidden: bool | None = None
    is_pinned: bool | None = None
    is_locked: bool | None = None


class ResolveReportRequest(BaseModel):
    status: str = Field(..., pattern="^(resolved|dismissed)$")


class BanUserRequest(BaseModel):
    banned: bool = True
    hide_posts: bool = False


class _MetaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta: dict[str, str] = {}
        self.in_title = False
        self.title_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "title":
            self.in_title = True
            return
        if t != "meta":
            return
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}
        key = (attr_map.get("property") or attr_map.get("name") or "").lower()
        content = attr_map.get("content", "")
        if key and content and key not in self.meta:
            self.meta[key] = content

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)


def _norm_text(text: str | None) -> str:
    raw = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", raw).strip()


def _admin_ids_from_env() -> set[int]:
    raw = os.getenv("ADMIN_USER_IDS", "")
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


def _get_user_flags(cur, user_id: int | None) -> tuple[bool, bool]:
    if not user_id:
        return False, False
    cur.execute("SELECT is_admin, is_banned FROM users WHERE id = %s LIMIT 1", (user_id,))
    row = cur.fetchone()
    if not row:
        return False, False
    is_admin = bool(row.get("is_admin")) or (int(user_id) in _admin_ids_from_env())
    is_banned = bool(row.get("is_banned"))
    return is_admin, is_banned


def _require_admin(cur, request: Request) -> dict:
    user = require_user(request)
    is_admin, _ = _get_user_flags(cur, user["id"])
    if not is_admin:
        raise HTTPException(status_code=403, detail="Acesso restrito à moderação.")
    return user


def _check_spam_content(text: str):
    for pat in BLOCKED_SPAM_PATTERNS:
        if re.search(pat, text or "", flags=re.IGNORECASE):
            raise HTTPException(status_code=400, detail="Conteúdo bloqueado pelo filtro anti-spam.")


def _send_mod_webhook(message: str):
    webhook = os.getenv("MOD_WEBHOOK_URL", "").strip()
    if not webhook:
        return

    def _worker():
        try:
            payload = json.dumps({"content": message[:1900]}).encode("utf-8")
            req = urllib.request.Request(
                webhook,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "CanITuneIt-Mod/1.0"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5):
                pass
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def _is_safe_public_url(url: str) -> tuple[bool, urllib.parse.ParseResult | None]:
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except Exception:
        return False, None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, None

    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
        return False, None

    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False, None
    except Exception:
        return False, None

    return True, parsed


def _guess_store_from_domain(domain: str) -> str:
    d = domain.lower().replace("www.", "")
    known = {
        "kabum.com.br": "KaBuM!",
        "mercadolivre.com.br": "Mercado Livre",
        "produto.mercadolivre.com.br": "Mercado Livre",
        "terabyteshop.com.br": "Terabyte",
        "pichau.com.br": "Pichau",
        "amazon.com.br": "Amazon",
        "magazineluiza.com.br": "Magalu",
        "aliexpress.com": "AliExpress",
        "pt.aliexpress.com": "AliExpress",
        "store.steampowered.com": "Steam",
        "nuuvem.com": "Nuuvem",
    }
    for k, label in known.items():
        if d == k or d.endswith("." + k):
            return label
    return d.split(".")[0].capitalize() if d else ""


def _fetch_link_preview(raw_url: str) -> dict:
    url = apply_ml_affiliate_params(raw_url.strip())
    ok, parsed = _is_safe_public_url(url)
    if not ok or not parsed:
        raise HTTPException(status_code=400, detail="Link inválido. Use uma URL pública começando com http:// ou https://.")

    domain = (parsed.hostname or "").lower().replace("www.", "")
    fallback = {
        "url": url,
        "domain": domain,
        "site_name": _guess_store_from_domain(domain),
        "title": None,
        "description": None,
        "image": None,
    }

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    }

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" not in ctype and "application/xhtml" not in ctype:
                return fallback
            raw_bytes = resp.read(220_000)
            charset = resp.headers.get_content_charset() or "utf-8"
            html = raw_bytes.decode(charset, errors="ignore")
    except Exception:
        return fallback

    parser = _MetaParser()
    try:
        parser.feed(html)
    except Exception:
        pass

    meta = parser.meta
    title = meta.get("og:title") or meta.get("twitter:title") or "".join(parser.title_parts).strip() or None
    desc = meta.get("og:description") or meta.get("twitter:description") or meta.get("description") or None
    img = meta.get("og:image") or meta.get("twitter:image") or None
    site_name = meta.get("og:site_name") or fallback["site_name"]

    if img:
        img = urllib.parse.urljoin(url, img)
        if not img.startswith(("http://", "https://")):
            img = None

    return {
        "url": url,
        "domain": domain,
        "site_name": site_name[:80] if site_name else domain,
        "title": title[:200] if title else None,
        "description": desc[:280] if desc else None,
        "image": img,
    }


def _save_post_image(user_id: int, image_data: str) -> str:
    m = DATA_URL_RE.match(image_data.strip())
    if not m:
        raise HTTPException(status_code=400, detail="Formato de imagem inválido. Envie JPG, PNG ou WebP.")
    ext = "jpg" if m.group(1).lower() in ("jpeg", "jpg") else m.group(1).lower()
    raw_bytes = base64.b64decode(m.group(2))
    if len(raw_bytes) > 4 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Imagem muito grande (máximo 4 MB).")

    filename = f"post_{user_id}_{int(time.time())}_{secrets.token_hex(4)}.{ext}"
    (POST_UPLOADS_DIR / filename).write_bytes(raw_bytes)
    return f"/static/uploads/posts/{filename}"


def _quick_verify_log(filename: str | None, content: str | None) -> tuple[bool, int | None, float | None]:
    if not content or len(content) < 40:
        return False, None, None

    low_name = (filename or "").lower()
    is_afterburner = "framerate" in content.lower() or "frametime" in content.lower() or low_name.endswith(".hml")
    is_rtss = "average framerate" in content.lower() or "1% low framerate" in content.lower()
    if not (is_afterburner or is_rtss):
        return False, None, None

    avg_fps = None
    low_1 = None

    m_avg = re.search(r"average\s+framerate\s*:\s*([0-9]+(?:[.,][0-9]+)?)", content, flags=re.IGNORECASE)
    if m_avg:
        avg_fps = round(float(m_avg.group(1).replace(",", ".")))

    m_1low = re.search(r"1%\s*low\s+framerate\s*:\s*([0-9]+(?:[.,][0-9]+)?)", content, flags=re.IGNORECASE)
    if m_1low:
        low_1 = round(float(m_1low.group(1).replace(",", ".")), 1)

    return True, avg_fps, low_1


def _apply_wishlist_priority(cur, user_id: int | None, posts: list[dict]) -> list[dict]:
    for p in posts:
        p["matches_wishlist"] = False
        p["wishlist_match_reason"] = None
        p["_prio_rank"] = 0

    if not user_id or not posts:
        for p in posts:
            p.pop("_prio_rank", None)
        return posts

    cur.execute("SELECT target_name, target_price, priority FROM user_wishlist WHERE user_id = %s", (user_id,))
    hw_wishlist = cur.fetchall()

    cur.execute(
        "SELECT appid, name FROM user_steam_games WHERE user_id = %s AND is_wishlisted = TRUE AND is_owned = FALSE",
        (user_id,),
    )
    steam_rows = cur.fetchall()
    steam_wl_ids = {int(r["appid"]) for r in steam_rows if r.get("appid")}
    steam_wl_names = [_norm_text(r["name"]) for r in steam_rows if r.get("name") and len(r["name"].strip()) >= 4]

    prio_weight = {"high": 3, "medium": 2, "low": 1}

    for p in posts:
        if p.get("post_type") != "promo":
            continue

        kind = p.get("promo_kind") or "hardware"
        pv = p.get("link_preview_json") or {}
        haystack = _norm_text(f"{p.get('title', '')} {p.get('body', '')} {pv.get('title', '')}")

        if kind == "game":
            aid = p.get("steam_appid") or p.get("game_steam_appid")
            if aid and int(aid) in steam_wl_ids:
                p["matches_wishlist"] = True
                p["wishlist_match_reason"] = "Na sua Lista de Desejos da Steam"
                p["_prio_rank"] = 4
            else:
                for gname in steam_wl_names:
                    if gname and gname in haystack:
                        p["matches_wishlist"] = True
                        p["wishlist_match_reason"] = "Na sua Lista de Desejos da Steam"
                        p["_prio_rank"] = 3
                        break

        elif kind == "hardware" and hw_wishlist:
            hay_tokens = set(haystack.split())
            best_rank = 0
            best_reason = None

            for w in hw_wishlist:
                norm_target = _norm_text(w["target_name"])
                if not norm_target:
                    continue
                tokens = [t for t in norm_target.split() if len(t) >= 2 and t not in _HW_STOPWORDS]
                if not tokens:
                    tokens = norm_target.split()

                matched = norm_target in haystack or (
                    len(tokens) >= 1 and all(t in hay_tokens for t in tokens[:3])
                )
                if not matched:
                    continue

                rank = prio_weight.get(w.get("priority") or "medium", 2)
                reason = f"Na sua lista ({w['target_name']})"

                target_price = float(w["target_price"]) if w.get("target_price") is not None else None
                promo_price = float(p["promo_price"]) if p.get("promo_price") is not None else None
                if target_price is not None and promo_price is not None and promo_price <= target_price:
                    rank += 2
                    reason = f"Abaixo da sua meta ({w['target_name']})"

                if rank > best_rank:
                    best_rank = rank
                    best_reason = reason

            if best_rank > 0:
                p["matches_wishlist"] = True
                p["wishlist_match_reason"] = best_reason
                p["_prio_rank"] = best_rank

    posts.sort(
        key=lambda item: (
            0 if item.get("is_pinned") else 1,
            0 if item["matches_wishlist"] else 1,
            -item["_prio_rank"],
        )
    )
    for p in posts:
        p.pop("_prio_rank", None)
    return posts


@router.post("/link-preview")
def preview_link(payload: LinkPreviewRequest, request: Request):
    require_user(request)
    return _fetch_link_preview(payload.url)


@router.get("/posts")
def list_posts(
    request: Request,
    q: str = Query("", max_length=120),
    gpu: str = Query("", max_length=80),
    store: str = Query("", max_length=60),
    game: str = Query("", max_length=120),
    post_type: str = Query("all", pattern="^(all|tuning|promo|question|general)$"),
    promo_kind: str = Query("all", pattern="^(all|hardware|game)$"),
    sort: str = Query("recent", pattern="^(votes|recent|unanswered)$"),
    verified_only: bool = Query(False),
    following_only: bool = Query(False),
    include_hidden: bool = Query(False),
    limit: int = Query(30, ge=1, le=60),
):
    current_user = get_current_user(request)
    uid = current_user["id"] if current_user else 0

    with get_conn() as conn, conn.cursor() as cur:
        is_admin, _ = _get_user_flags(cur, uid)

        clauses = ["1=1"]
        params: list = [uid]

        if not (is_admin and include_hidden):
            clauses.append("fp.is_hidden = FALSE")

        if following_only:
            if uid:
                clauses.append("fp.user_id IN (SELECT following_id FROM user_follows WHERE follower_id = %s)")
                params.append(uid)
            else:
                clauses.append("1=0")

        if post_type != "all":
            clauses.append("fp.post_type = %s")
            params.append(post_type)

        if post_type == "promo" and promo_kind != "all":
            clauses.append("fp.promo_kind = %s")
            params.append(promo_kind)

        if q.strip():
            like = f"%{q.strip()}%"
            clauses.append(
                "(fp.title ILIKE %s OR fp.body ILIKE %s OR COALESCE(gm.title, '') ILIKE %s "
                "OR COALESCE(g.chipset, '') ILIKE %s OR COALESCE(fp.promo_store, '') ILIKE %s "
                "OR u.username ILIKE %s)"
            )
            params.extend([like, like, like, like, like, like])

        if gpu.strip() and gpu.strip().lower() != "all":
            clauses.append("COALESCE(g.chipset, '') ILIKE %s")
            params.append(f"%{gpu.strip()}%")

        if store.strip() and store.strip().lower() != "all":
            clauses.append("COALESCE(fp.promo_store, '') ILIKE %s")
            params.append(f"%{store.strip()}%")

        if game.strip():
            clauses.append("fp.game_slug = %s")
            params.append(game.strip())

        if verified_only:
            clauses.append("fp.is_verified_log = TRUE")

        if sort == "unanswered":
            clauses.append("(SELECT COUNT(*) FROM forum_comments fc WHERE fc.post_id = fp.id) = 0")
            order_sql = "fp.is_pinned DESC, fp.created_at DESC"
        elif sort == "votes":
            order_sql = "fp.is_pinned DESC, votes_count DESC, fp.created_at DESC"
        else:
            order_sql = "fp.is_pinned DESC, fp.created_at DESC"

        where_sql = " AND ".join(clauses)
        params.append(limit)

        cur.execute(
            f"""
            SELECT
                fp.id,
                fp.user_id,
                fp.post_type,
                fp.promo_kind,
                fp.steam_appid,
                fp.game_slug,
                fp.gpu_id,
                fp.title,
                fp.body,
                fp.settings_json,
                fp.reported_fps,
                fp.resolution,
                fp.upscaler,
                fp.is_verified_log,
                fp.is_hidden,
                fp.is_pinned,
                fp.is_locked,
                fp.image_url,
                fp.promo_url,
                fp.promo_price,
                fp.promo_store,
                fp.link_preview_json,
                fp.created_at,
                u.username AS author_username,
                u.avatar_url AS author_avatar,
                u.provider AS author_provider,
                u.is_banned AS author_banned,
                gm.title AS game_title,
                gm.steam_appid AS game_steam_appid,
                g.chipset AS gpu_name,
                (SELECT COUNT(*) FROM forum_votes fv WHERE fv.post_id = fp.id)::int AS votes_count,
                (SELECT COUNT(*) FROM forum_comments fc WHERE fc.post_id = fp.id)::int AS comments_count,
                (SELECT COUNT(*) FROM forum_reports fr WHERE fr.post_id = fp.id AND fr.status = 'open')::int AS open_reports_count,
                EXISTS(SELECT 1 FROM forum_votes fv WHERE fv.post_id = fp.id AND fv.user_id = %s) AS user_voted
            FROM forum_posts fp
            JOIN users u ON u.id = fp.user_id
            LEFT JOIN games gm ON gm.slug = fp.game_slug
            LEFT JOIN gpus g ON g.id = fp.gpu_id
            WHERE {where_sql}
            ORDER BY {order_sql}
            LIMIT %s
            """,
            params,
        )
        posts = cur.fetchall()
        for p in posts:
            if p.get("promo_price") is not None:
                p["promo_price"] = float(p["promo_price"])

        posts = _apply_wishlist_priority(cur, current_user["id"] if current_user else None, posts)

        cur.execute(
            """
            SELECT g.chipset AS name, COUNT(*)::int AS total
            FROM forum_posts fp
            JOIN gpus g ON g.id = fp.gpu_id
            WHERE fp.is_hidden = FALSE
            GROUP BY g.chipset
            ORDER BY total DESC, g.chipset ASC
            LIMIT 8
            """
        )
        popular_gpus = [r["name"] for r in cur.fetchall()]

        cur.execute(
            """
            SELECT fp.promo_store AS name, COUNT(*)::int AS total
            FROM forum_posts fp
            WHERE fp.is_hidden = FALSE AND fp.post_type = 'promo' AND COALESCE(fp.promo_store, '') <> ''
            GROUP BY fp.promo_store
            ORDER BY total DESC, fp.promo_store ASC
            LIMIT 10
            """
        )
        popular_stores = [r["name"] for r in cur.fetchall()]

        open_reports_total = 0
        if is_admin:
            cur.execute("SELECT COUNT(*)::int AS total FROM forum_reports WHERE status = 'open'")
            open_reports_total = cur.fetchone()["total"]

    if not popular_gpus:
        popular_gpus = ["Intel Iris Xe", "GTX 1650", "RX 580", "RTX 3060", "RTX 4060"]

    return {
        "posts": posts,
        "popular_gpus": popular_gpus,
        "popular_stores": popular_stores,
        "is_admin": is_admin,
        "open_reports_total": open_reports_total,
    }


@router.get("/posts/{post_id}")
def get_post_detail(post_id: int, request: Request):
    current_user = get_current_user(request)
    uid = current_user["id"] if current_user else 0

    with get_conn() as conn, conn.cursor() as cur:
        is_admin, _ = _get_user_flags(cur, uid)

        cur.execute(
            """
            SELECT
                fp.id,
                fp.user_id,
                fp.post_type,
                fp.promo_kind,
                fp.steam_appid,
                fp.game_slug,
                fp.gpu_id,
                fp.title,
                fp.body,
                fp.settings_json,
                fp.reported_fps,
                fp.resolution,
                fp.upscaler,
                fp.is_verified_log,
                fp.is_hidden,
                fp.is_pinned,
                fp.is_locked,
                fp.image_url,
                fp.promo_url,
                fp.promo_price,
                fp.promo_store,
                fp.link_preview_json,
                fp.created_at,
                u.username AS author_username,
                u.avatar_url AS author_avatar,
                u.provider AS author_provider,
                gm.title AS game_title,
                gm.steam_appid AS game_steam_appid,
                g.chipset AS gpu_name,
                (SELECT COUNT(*) FROM forum_votes fv WHERE fv.post_id = fp.id)::int AS votes_count,
                (SELECT COUNT(*) FROM forum_comments fc WHERE fc.post_id = fp.id)::int AS comments_count,
                EXISTS(SELECT 1 FROM forum_votes fv WHERE fv.post_id = fp.id AND fv.user_id = %s) AS user_voted
            FROM forum_posts fp
            JOIN users u ON u.id = fp.user_id
            LEFT JOIN games gm ON gm.slug = fp.game_slug
            LEFT JOIN gpus g ON g.id = fp.gpu_id
            WHERE fp.id = %s
            LIMIT 1
            """,
            (uid, post_id),
        )
        post = cur.fetchone()
        if not post or (post.get("is_hidden") and not is_admin and post["user_id"] != uid):
            raise HTTPException(status_code=404, detail="Publicação não encontrada.")
        if post.get("promo_price") is not None:
            post["promo_price"] = float(post["promo_price"])

        cur.execute(
            """
            SELECT
                fc.id,
                fc.user_id,
                fc.body,
                fc.created_at,
                u.username AS author_username,
                u.avatar_url AS author_avatar,
                g.chipset AS author_gpu
            FROM forum_comments fc
            JOIN users u ON u.id = fc.user_id
            LEFT JOIN user_rigs ur ON ur.user_id = u.id
            LEFT JOIN gpus g ON g.id = ur.gpu_id
            WHERE fc.post_id = %s
            ORDER BY fc.created_at ASC
            """,
            (post_id,),
        )
        comments = cur.fetchall()

        related = []
        if post["post_type"] == "promo":
            if post.get("promo_kind"):
                cur.execute(
                    """
                    SELECT fp.id, fp.title, fp.promo_price, fp.promo_store, fp.promo_kind
                    FROM forum_posts fp
                    WHERE fp.is_hidden = FALSE AND fp.post_type = 'promo' AND fp.promo_kind = %s AND fp.id <> %s
                    ORDER BY fp.created_at DESC
                    LIMIT 5
                    """,
                    (post["promo_kind"], post_id),
                )
            else:
                cur.execute(
                    """
                    SELECT fp.id, fp.title, fp.promo_price, fp.promo_store, fp.promo_kind
                    FROM forum_posts fp
                    WHERE fp.is_hidden = FALSE AND fp.post_type = 'promo' AND fp.id <> %s
                    ORDER BY fp.created_at DESC
                    LIMIT 5
                    """,
                    (post_id,),
                )
            related = cur.fetchall()
            for r in related:
                if r.get("promo_price") is not None:
                    r["promo_price"] = float(r["promo_price"])
        elif post["gpu_id"]:
            cur.execute(
                """
                SELECT fp.id, fp.title, fp.reported_fps, fp.resolution, gm.title AS game_title
                FROM forum_posts fp
                LEFT JOIN games gm ON gm.slug = fp.game_slug
                WHERE fp.is_hidden = FALSE AND fp.gpu_id = %s AND fp.id <> %s
                ORDER BY fp.created_at DESC
                LIMIT 5
                """,
                (post["gpu_id"], post_id),
            )
            related = cur.fetchall()

    return {
        "post": post,
        "comments": comments,
        "related_posts": related,
        "can_delete": bool(current_user and (current_user["id"] == post["user_id"] or is_admin)),
        "is_admin": is_admin,
    }


@router.post("/posts")
def create_post(payload: CreatePostRequest, request: Request):
    user = require_user(request)
    _check_spam_content(f"{payload.title} {payload.body} {payload.promo_url or ''}")

    with get_conn() as conn, conn.cursor() as cur:
        is_admin, is_banned = _get_user_flags(cur, user["id"])
        if is_banned:
            raise HTTPException(status_code=403, detail="Sua conta está suspensa de publicar no fórum.")

        if not is_admin:
            cur.execute(
                "SELECT COUNT(*)::int AS total FROM forum_posts WHERE user_id = %s AND created_at > NOW() - INTERVAL '1 hour'",
                (user["id"],),
            )
            if cur.fetchone()["total"] >= MAX_POSTS_PER_HOUR:
                raise HTTPException(status_code=429, detail=f"Limite de {MAX_POSTS_PER_HOUR} publicações por hora atingido.")

    image_url = _save_post_image(user["id"], payload.image_data) if payload.image_data else None

    promo_url = apply_ml_affiliate_params((payload.promo_url or "").strip()) or None
    promo_store = (payload.promo_store or "").strip() or None
    link_preview = dict(payload.link_preview_json) if isinstance(payload.link_preview_json, dict) else None
    promo_kind = None
    steam_appid = None

    if payload.post_type == "promo":
        if not promo_url:
            raise HTTPException(status_code=400, detail="Informe o link da promoção.")
        if not link_preview:
            link_preview = _fetch_link_preview(promo_url)
        else:
            if link_preview.get("url"):
                link_preview["url"] = apply_ml_affiliate_params(str(link_preview["url"]))
            else:
                link_preview["url"] = promo_url
        if not promo_store and isinstance(link_preview, dict):
            promo_store = (link_preview.get("site_name") or link_preview.get("domain") or "")[:80] or None

        m_app = re.search(r"/app/(\d+)", promo_url)
        if m_app:
            steam_appid = int(m_app.group(1))

        promo_kind = payload.promo_kind or ("game" if (steam_appid or payload.game_slug) else "hardware")

    verified = bool(payload.is_verified_log)
    reported_fps = payload.reported_fps
    settings_data = dict(payload.settings_json or {})

    if payload.log_content:
        ok, log_avg, log_1low = _quick_verify_log(payload.log_filename, payload.log_content)
        if ok:
            verified = True
            if log_avg and not reported_fps:
                reported_fps = log_avg
            if log_1low:
                settings_data["_fps_1_low"] = log_1low
            if payload.log_filename:
                settings_data["_log_filename"] = payload.log_filename[:120]

    with get_conn() as conn:
        with conn.cursor() as cur:
            game_slug = payload.game_slug.strip() if payload.game_slug else None
            if game_slug:
                cur.execute("SELECT slug, steam_appid FROM games WHERE slug = %s LIMIT 1", (game_slug,))
                gm_row = cur.fetchone()
                if not gm_row:
                    game_slug = None
                elif not steam_appid and gm_row.get("steam_appid"):
                    steam_appid = int(gm_row["steam_appid"])

            cur.execute(
                """
                INSERT INTO forum_posts
                    (user_id, post_type, promo_kind, steam_appid, game_slug, gpu_id, title, body, settings_json,
                     reported_fps, resolution, upscaler, is_verified_log,
                     image_url, promo_url, promo_price, promo_store, link_preview_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    user["id"],
                    payload.post_type,
                    promo_kind,
                    steam_appid,
                    game_slug,
                    payload.gpu_id if payload.post_type == "tuning" else None,
                    payload.title.strip(),
                    payload.body.strip(),
                    Json(settings_data) if settings_data else None,
                    reported_fps if payload.post_type == "tuning" else None,
                    ((payload.resolution or "").strip() or None) if payload.post_type == "tuning" else None,
                    ((payload.upscaler or "").strip() or None) if payload.post_type == "tuning" else None,
                    verified if payload.post_type == "tuning" else False,
                    image_url,
                    promo_url,
                    payload.promo_price if payload.post_type == "promo" else None,
                    promo_store,
                    Json(link_preview) if link_preview else None,
                ),
            )
            new_id = cur.fetchone()["id"]
            if payload.post_type == "promo":
                notify_promo_matches(
                    cur=cur,
                    post_id=new_id,
                    author_id=user["id"],
                    promo_kind=promo_kind or "hardware",
                    title=payload.title.strip(),
                    body=payload.body.strip(),
                    promo_price=payload.promo_price,
                    steam_appid=steam_appid,
                    link_preview=link_preview,
                )
        conn.commit()

    _send_mod_webhook(
        f"🆕 **Novo post no Fórum** (#{new_id}) · `{payload.post_type}`\n"
        f"**Autor:** {user['username']} (id {user['id']})\n"
        f"**Título:** {payload.title.strip()}"
    )
    return {"id": new_id, "is_verified_log": verified}


@router.post("/posts/{post_id}/vote")
def toggle_vote(post_id: int, request: Request):
    user = require_user(request)

    with get_conn() as conn:
        with conn.cursor() as cur:
            _, is_banned = _get_user_flags(cur, user["id"])
            if is_banned:
                raise HTTPException(status_code=403, detail="Conta suspensa.")

            cur.execute("SELECT 1 FROM forum_posts WHERE id = %s AND is_hidden = FALSE", (post_id,))
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Publicação não encontrada.")

            cur.execute(
                "DELETE FROM forum_votes WHERE user_id = %s AND post_id = %s RETURNING post_id",
                (user["id"], post_id),
            )
            if cur.fetchone():
                voted = False
            else:
                cur.execute(
                    "INSERT INTO forum_votes (user_id, post_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (user["id"], post_id),
                )
                voted = True

            cur.execute("SELECT COUNT(*)::int AS total FROM forum_votes WHERE post_id = %s", (post_id,))
            total = cur.fetchone()["total"]
        conn.commit()

    return {"voted": voted, "votes_count": total}


@router.post("/posts/{post_id}/comments")
def create_comment(post_id: int, payload: CreateCommentRequest, request: Request):
    user = require_user(request)
    _check_spam_content(payload.body)

    with get_conn() as conn:
        with conn.cursor() as cur:
            is_admin, is_banned = _get_user_flags(cur, user["id"])
            if is_banned:
                raise HTTPException(status_code=403, detail="Sua conta está suspensa de comentar.")

            cur.execute("SELECT is_locked, is_hidden FROM forum_posts WHERE id = %s", (post_id,))
            post_row = cur.fetchone()
            if not post_row or post_row["is_hidden"]:
                raise HTTPException(status_code=404, detail="Publicação não encontrada.")
            if post_row["is_locked"] and not is_admin:
                raise HTTPException(status_code=403, detail="Este tópico está trancado pela moderação.")

            if not is_admin:
                cur.execute(
                    "SELECT COUNT(*)::int AS total FROM forum_comments WHERE user_id = %s AND created_at > NOW() - INTERVAL '1 hour'",
                    (user["id"],),
                )
                if cur.fetchone()["total"] >= MAX_COMMENTS_PER_HOUR:
                    raise HTTPException(status_code=429, detail=f"Limite de {MAX_COMMENTS_PER_HOUR} comentários por hora atingido.")

            cur.execute(
                """
                INSERT INTO forum_comments (post_id, user_id, body)
                VALUES (%s, %s, %s)
                RETURNING id, user_id, body, created_at
                """,
                (post_id, user["id"], payload.body.strip()),
            )
            comment = cur.fetchone()
            notify_post_comment(cur, post_id, user["id"], user["username"])

            cur.execute(
                """
                SELECT g.chipset AS author_gpu
                FROM user_rigs ur
                JOIN gpus g ON g.id = ur.gpu_id
                WHERE ur.user_id = %s
                LIMIT 1
                """,
                (user["id"],),
            )
            rig_row = cur.fetchone()
        conn.commit()

    return {
        "id": comment["id"],
        "user_id": comment["user_id"],
        "body": comment["body"],
        "created_at": comment["created_at"],
        "author_username": user["username"],
        "author_avatar": user["avatar_url"],
        "author_gpu": rig_row["author_gpu"] if rig_row else None,
    }


@router.post("/posts/{post_id}/report")
def report_post(post_id: int, payload: ReportPostRequest, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT title FROM forum_posts WHERE id = %s", (post_id,))
            post_row = cur.fetchone()
            if not post_row:
                raise HTTPException(status_code=404, detail="Publicação não encontrada.")

            cur.execute(
                """
                INSERT INTO forum_reports (post_id, reporter_id, reason, details)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (post_id, reporter_id) DO UPDATE SET
                    reason = EXCLUDED.reason,
                    details = EXCLUDED.details,
                    status = 'open'
                """,
                (post_id, user["id"], payload.reason, (payload.details or "").strip() or None),
            )
            cur.execute(
                "SELECT COUNT(*)::int AS total FROM forum_reports WHERE post_id = %s AND status = 'open'",
                (post_id,),
            )
            open_count = cur.fetchone()["total"]
        conn.commit()

    _send_mod_webhook(
        f"**Denúncia no Fórum** (Post #{post_id})\n"
        f"**Título:** {post_row['title']}\n"
        f"**Motivo:** `{payload.reason}` · **Denunciado por:** {user['username']}\n"
        f"**Total abertas:** {open_count}"
    )
    return {"ok": True, "open_reports": open_count}


@router.patch("/posts/{post_id}/moderate")
def moderate_post(post_id: int, payload: ModeratePostRequest, request: Request):
    with get_conn() as conn:
        with conn.cursor() as cur:
            _require_admin(cur, request)
            updates = []
            params = []
            if payload.is_hidden is not None:
                updates.append("is_hidden = %s")
                params.append(payload.is_hidden)
            if payload.is_pinned is not None:
                updates.append("is_pinned = %s")
                params.append(payload.is_pinned)
            if payload.is_locked is not None:
                updates.append("is_locked = %s")
                params.append(payload.is_locked)
            if not updates:
                return {"ok": True}
            params.append(post_id)
            cur.execute(
                f"UPDATE forum_posts SET {', '.join(updates)} WHERE id = %s RETURNING id, is_hidden, is_pinned, is_locked",
                params,
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Publicação não encontrada.")
        conn.commit()
    return row


@router.delete("/posts/{post_id}")
def delete_post(post_id: int, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            is_admin, _ = _get_user_flags(cur, user["id"])
            if is_admin:
                cur.execute("DELETE FROM forum_posts WHERE id = %s RETURNING id", (post_id,))
            else:
                cur.execute(
                    "DELETE FROM forum_posts WHERE id = %s AND user_id = %s RETURNING id",
                    (post_id, user["id"]),
                )
            if not cur.fetchone():
                raise HTTPException(status_code=403, detail="Você só pode excluir suas próprias publicações.")
        conn.commit()
    return {"ok": True}


@router.get("/moderation/queue")
def get_moderation_queue(request: Request):
    with get_conn() as conn, conn.cursor() as cur:
        _require_admin(cur, request)
        cur.execute(
            """
            SELECT
                fr.id,
                fr.post_id,
                fr.reason,
                fr.details,
                fr.status,
                fr.created_at,
                rep.username AS reporter_username,
                fp.title AS post_title,
                fp.post_type,
                fp.is_hidden,
                fp.user_id AS author_id,
                aut.username AS author_username,
                aut.is_banned AS author_banned
            FROM forum_reports fr
            JOIN users rep ON rep.id = fr.reporter_id
            JOIN forum_posts fp ON fp.id = fr.post_id
            JOIN users aut ON aut.id = fp.user_id
            WHERE fr.status = 'open'
            ORDER BY fr.created_at DESC
            LIMIT 50
            """
        )
        reports = cur.fetchall()
    return {"reports": reports}


@router.patch("/moderation/reports/{report_id}")
def resolve_report(report_id: int, payload: ResolveReportRequest, request: Request):
    with get_conn() as conn:
        with conn.cursor() as cur:
            _require_admin(cur, request)
            cur.execute(
                "UPDATE forum_reports SET status = %s WHERE id = %s RETURNING id",
                (payload.status, report_id),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=404, detail="Denúncia não encontrada.")
        conn.commit()
    return {"ok": True}


@router.post("/users/{target_user_id}/ban")
def toggle_ban_user(target_user_id: int, payload: BanUserRequest, request: Request):
    with get_conn() as conn:
        with conn.cursor() as cur:
            admin = _require_admin(cur, request)
            if target_user_id == admin["id"]:
                raise HTTPException(status_code=400, detail="Você não pode banir a própria conta.")
            cur.execute(
                "UPDATE users SET is_banned = %s WHERE id = %s RETURNING id, username, is_banned",
                (payload.banned, target_user_id),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Usuário não encontrado.")
            if payload.banned and payload.hide_posts:
                cur.execute("UPDATE forum_posts SET is_hidden = TRUE WHERE user_id = %s", (target_user_id,))
        conn.commit()
    return row


@router.get("/game-reports")
def get_game_community_reports(
    game_slug: str = Query(..., min_length=1, max_length=120),
    gpu_id: int | None = Query(default=None),
    limit: int = Query(6, ge=1, le=20),
):
    with get_conn() as conn, conn.cursor() as cur:
        user_gpu_tier = None
        if gpu_id:
            cur.execute("SELECT performance_tier FROM gpus WHERE id = %s LIMIT 1", (gpu_id,))
            row = cur.fetchone()
            if row:
                user_gpu_tier = row["performance_tier"]

        cur.execute(
            """
            SELECT
                fp.id,
                fp.user_id,
                fp.title,
                fp.reported_fps,
                fp.resolution,
                fp.upscaler,
                fp.is_verified_log,
                fp.settings_json,
                fp.created_at,
                u.username AS author_username,
                u.avatar_url AS author_avatar,
                g.id AS gpu_id,
                g.chipset AS gpu_name,
                g.performance_tier AS gpu_tier,
                (SELECT COUNT(*) FROM forum_votes fv WHERE fv.post_id = fp.id)::int AS votes_count
            FROM forum_posts fp
            JOIN users u ON u.id = fp.user_id
            LEFT JOIN gpus g ON g.id = fp.gpu_id
            WHERE fp.is_hidden = FALSE
              AND fp.post_type = 'tuning'
              AND fp.game_slug = %s
            ORDER BY
                CASE WHEN %s IS NOT NULL AND fp.gpu_id = %s THEN 0 ELSE 1 END,
                CASE WHEN %s IS NOT NULL AND g.performance_tier IS NOT NULL
                     THEN ABS(g.performance_tier - %s) ELSE 99 END,
                fp.is_verified_log DESC,
                votes_count DESC,
                fp.created_at DESC
            LIMIT %s
            """,
            (game_slug, gpu_id, gpu_id, user_gpu_tier, user_gpu_tier, limit),
        )
        rows = cur.fetchall()

    for r in rows:
        r["same_gpu"] = bool(gpu_id and r.get("gpu_id") == gpu_id)
        r["similar_gpu"] = bool(
            not r["same_gpu"]
            and user_gpu_tier is not None
            and r.get("gpu_tier") is not None
            and abs(r["gpu_tier"] - user_gpu_tier) <= 1
        )

    return {"reports": rows}


@router.get("/users/search")
def search_users(
    q: str = Query("", max_length=60),
    limit: int = Query(36, ge=1, le=60),
):
    term = q.strip()
    clauses = ["u.provider <> 'bot'", "u.is_banned = FALSE"]
    params: list = []

    if term:
        like = f"%{term}%"
        clauses.append("(u.username ILIKE %s OR COALESCE(g.chipset, '') ILIKE %s)")
        params.extend([like, like])

    where_sql = " AND ".join(clauses)
    params.append(limit)

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                u.id,
                u.username,
                u.avatar_url,
                u.provider,
                u.bio,
                u.setup_photo_url,
                u.created_at,
                g.chipset AS gpu_name,
                (SELECT COUNT(*) FROM forum_posts fp WHERE fp.user_id = u.id AND fp.is_hidden = FALSE)::int AS posts_count,
                (SELECT COUNT(*) FROM user_follows f WHERE f.following_id = u.id)::int AS followers_count,
                (SELECT COUNT(*) FROM user_profile_likes pl WHERE pl.target_user_id = u.id)::int AS profile_likes_count
            FROM users u
            LEFT JOIN user_rigs ur ON ur.user_id = u.id
            LEFT JOIN gpus g ON g.id = ur.gpu_id
            WHERE {where_sql}
            ORDER BY profile_likes_count DESC, followers_count DESC, posts_count DESC, u.username ASC
            LIMIT %s
            """,
            params,
        )
        users = cur.fetchall()
    return {"users": users}
