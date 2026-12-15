import re
import unicodedata

from fastapi import APIRouter, Query, Request

from web.db import get_conn
from web.services.auth import require_user

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

_HW_STOPWORDS = {
    "de", "da", "do", "das", "dos", "para", "com", "sem", "em",
    "placa", "video", "processador", "memoria", "ram", "fonte", "monitor",
}


def _norm_text(text: str | None) -> str:
    raw = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", raw).strip()


def notify_post_comment(cur, post_id: int, commenter_id: int, commenter_name: str) -> None:
    """Cria notificação para o autor do tópico quando outro usuário comenta."""
    cur.execute("SELECT user_id, title FROM forum_posts WHERE id = %s LIMIT 1", (post_id,))
    post = cur.fetchone()
    if not post or post["user_id"] == commenter_id:
        return

    cur.execute(
        """
        INSERT INTO notifications (user_id, kind, title, body, link)
        VALUES (%s, 'comment', %s, %s, %s)
        """,
        (
            post["user_id"],
            f"{commenter_name} comentou no seu tópico"[:180],
            (post["title"] or "")[:280],
            f"/forum/post?id={post_id}",
        ),
    )


def notify_promo_matches(
    cur,
    post_id: int,
    author_id: int,
    promo_kind: str,
    title: str,
    body: str,
    promo_price: float | None = None,
    steam_appid: int | None = None,
    link_preview: dict | None = None,
) -> None:
    """Notifica usuários cuja lista de desejos (Hardware ou Steam) bate com a promoção."""
    pv = link_preview or {}
    haystack = _norm_text(f"{title} {body} {pv.get('title', '')}")
    link = f"/forum/post?id={post_id}"

    if promo_kind == "game":
        if steam_appid:
            cur.execute(
                """
                SELECT DISTINCT user_id
                FROM user_steam_games
                WHERE appid = %s
                  AND is_wishlisted = TRUE
                  AND is_owned = FALSE
                  AND user_id <> %s
                """,
                (int(steam_appid), author_id),
            )
            recipients = [r["user_id"] for r in cur.fetchall()]
        else:
            cur.execute(
                """
                SELECT user_id, name
                FROM user_steam_games
                WHERE is_wishlisted = TRUE
                  AND is_owned = FALSE
                  AND name IS NOT NULL
                  AND user_id <> %s
                """,
                (author_id,),
            )
            recipients = []
            seen = set()
            for r in cur.fetchall():
                gname = _norm_text(r["name"])
                if len(gname) >= 4 and gname in haystack and r["user_id"] not in seen:
                    seen.add(r["user_id"])
                    recipients.append(r["user_id"])

        for uid in recipients:
            cur.execute(
                """
                INSERT INTO notifications (user_id, kind, title, body, link)
                VALUES (%s, 'promo_game', %s, %s, %s)
                """,
                (
                    uid,
                    "Jogo da sua Wishlist Steam em promoção!",
                    title[:280],
                    link,
                ),
            )
        return

    # Promoção de hardware: cruza com user_wishlist (notify_deals = TRUE)
    cur.execute(
        """
        SELECT user_id, target_name, target_price
        FROM user_wishlist
        WHERE notify_deals = TRUE AND user_id <> %s
        """,
        (author_id,),
    )
    rows = cur.fetchall()
    if not rows:
        return

    hay_tokens = set(haystack.split())
    notified_users: set[int] = set()

    for w in rows:
        uid = w["user_id"]
        if uid in notified_users:
            continue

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

        notified_users.add(uid)
        target_price = float(w["target_price"]) if w.get("target_price") is not None else None
        below_target = target_price is not None and promo_price is not None and promo_price <= target_price

        notif_title = (
            f"Abaixo da sua meta: {w['target_name']}"
            if below_target
            else f"Promoção encontrada: {w['target_name']}"
        )

        cur.execute(
            """
            INSERT INTO notifications (user_id, kind, title, body, link)
            VALUES (%s, 'promo_hardware', %s, %s, %s)
            """,
            (uid, notif_title[:180], title[:280], link),
        )


@router.get("")
def list_notifications(request: Request, limit: int = Query(20, ge=1, le=50)):
    user = require_user(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, kind, title, body, link, is_read, created_at
            FROM notifications
            WHERE user_id = %s
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (user["id"], limit),
        )
        items = cur.fetchall()

        cur.execute(
            "SELECT COUNT(*)::int AS total FROM notifications WHERE user_id = %s AND is_read = FALSE",
            (user["id"],),
        )
        unread = cur.fetchone()["total"]

    return {"unread_count": unread, "notifications": items}


@router.post("/{notif_id}/read")
def mark_notification_read(notif_id: int, request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE notifications SET is_read = TRUE WHERE id = %s AND user_id = %s",
                (notif_id, user["id"]),
            )
        conn.commit()
    return {"ok": True}


@router.post("/read-all")
def mark_all_notifications_read(request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE notifications SET is_read = TRUE WHERE user_id = %s AND is_read = FALSE",
                (user["id"],),
            )
        conn.commit()
    return {"ok": True}
