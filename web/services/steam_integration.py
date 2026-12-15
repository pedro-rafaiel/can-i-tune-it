import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from psycopg2.extras import Json

from web.db import get_conn
from web.services.auth import require_user
from web.services.notifications import notify_promo_matches

router = APIRouter(prefix="/api/steam", tags=["steam"])

STEAM_OPENID_URL = "https://steamcommunity.com/openid/login"
HTTP_HEADERS = {"User-Agent": "CanITuneIt/1.0 (+https://canituneit.com.br)"}


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def _base_url() -> str:
    return _env("APP_BASE_URL", "http://localhost:8000").rstrip("/")


def _http_get_json(url: str, timeout: int = 10) -> dict:
    req = urllib.request.Request(url, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_prices_brl(appids: list[int]) -> dict[int, dict]:
    """Consulta preços em BRL em lotes usando filters=price_overview da Steam Store."""
    prices: dict[int, dict] = {}
    clean_ids = list(dict.fromkeys(int(a) for a in appids if a))
    for i in range(0, len(clean_ids), 40):
        batch = clean_ids[i:i + 40]
        ids_str = ",".join(str(x) for x in batch)
        url = f"https://store.steampowered.com/api/appdetails?appids={ids_str}&cc=br&filters=price_overview"
        try:
            data = _http_get_json(url, timeout=10)
        except Exception:
            continue
        for appid_str, entry in data.items():
            if not isinstance(entry, dict) or not entry.get("success"):
                continue
            inner = entry.get("data")
            if not isinstance(inner, dict):
                continue
            po = inner.get("price_overview")
            if not isinstance(po, dict):
                continue
            prices[int(appid_str)] = {
                "discount_percent": int(po.get("discount_percent") or 0),
                "initial_price": round((po.get("initial") or 0) / 100.0, 2),
                "final_price": round((po.get("final") or 0) / 100.0, 2),
                "initial_formatted": po.get("initial_formatted") or "",
                "final_formatted": po.get("final_formatted") or "",
            }
    return prices


def _fetch_app_name(appid: int) -> str | None:
    url = f"https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic"
    try:
        data = _http_get_json(url, timeout=6)
        entry = data.get(str(appid))
        if isinstance(entry, dict) and entry.get("success"):
            name = (entry.get("data") or {}).get("name")
            if name:
                return str(name)[:200]
    except Exception:
        pass
    return None


def _fetch_featured_specials() -> list[dict]:
    """Busca as promoções oficiais em destaque da Steam Store em BRL."""
    url = "https://store.steampowered.com/api/featuredcategories/?cc=br&l=brazilian"
    try:
        data = _http_get_json(url, timeout=10)
    except Exception:
        return []

    items = data.get("specials", {}).get("items") or []
    deals = []
    seen = set()
    for it in items:
        appid = it.get("id")
        if not appid or appid in seen:
            continue
        seen.add(appid)
        discount = int(it.get("discount_percent") or 0)
        if discount <= 0:
            continue
        deals.append({
            "appid": int(appid),
            "name": it.get("name") or f"App {appid}",
            "discount_percent": discount,
            "initial_price": round((it.get("original_price") or 0) / 100.0, 2),
            "final_price": round((it.get("final_price") or 0) / 100.0, 2),
            "image": it.get("header_image") or it.get("large_capsule_image") or f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
            "store_url": f"https://store.steampowered.com/app/{appid}/",
        })
    return deals


def _sync_user_steam_data(user_id: int, steam_id: str) -> dict:
    api_key = _env("STEAM_API_KEY")
    persona = None

    # 1. Nome do perfil na Steam
    if api_key:
        try:
            url = f"https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/?key={api_key}&steamids={steam_id}"
            players = _http_get_json(url).get("response", {}).get("players") or []
            if players:
                persona = players[0].get("personaname")
        except Exception:
            pass

    owned_map: dict[int, dict] = {}
    wishlist_ids: set[int] = set()
    privacy_warning = False

    # 2. Biblioteca de jogos (requer STEAM_API_KEY + perfil público)
    if api_key:
        try:
            url = (
                f"https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
                f"?key={api_key}&steamid={steam_id}&include_appinfo=1&include_played_free_games=1"
            )
            resp = _http_get_json(url).get("response") or {}
            games = resp.get("games") or []
            if not games:
                privacy_warning = True
            for g in games:
                aid = int(g["appid"])
                owned_map[aid] = {
                    "name": (g.get("name") or "")[:200],
                    "playtime_minutes": int(g.get("playtime_forever") or 0),
                }
        except Exception:
            privacy_warning = True

    # 3. Lista de desejos (IWishlistService/GetWishlist/v1)
    try:
        wl_url = f"https://api.steampowered.com/IWishlistService/GetWishlist/v1/?steamid={steam_id}"
        wl_items = _http_get_json(wl_url).get("response", {}).get("items") or []
        for it in wl_items:
            if it.get("appid"):
                wishlist_ids.add(int(it["appid"]))
    except Exception:
        pass

    all_appids = set(owned_map.keys()) | wishlist_ids

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET steam_id = %s,
                    steam_persona = COALESCE(%s, steam_persona),
                    steam_synced_at = NOW()
                WHERE id = %s
                """,
                (steam_id, persona, user_id),
            )
            cur.execute("DELETE FROM user_steam_games WHERE user_id = %s", (user_id,))

            if all_appids:
                cur.execute(
                    "SELECT steam_appid, title FROM games WHERE steam_appid = ANY(%s)",
                    (list(all_appids),),
                )
                local_titles = {int(r["steam_appid"]): r["title"] for r in cur.fetchall() if r["steam_appid"]}

                for aid in all_appids:
                    owned_info = owned_map.get(aid)
                    name = (owned_info["name"] if owned_info and owned_info["name"] else local_titles.get(aid)) or None
                    cur.execute(
                        """
                        INSERT INTO user_steam_games (user_id, appid, name, playtime_minutes, is_owned, is_wishlisted, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, NOW())
                        """,
                        (
                            user_id,
                            aid,
                            name,
                            owned_info["playtime_minutes"] if owned_info else 0,
                            aid in owned_map,
                            aid in wishlist_ids,
                        ),
                    )
        conn.commit()

    return {
        "steam_id": steam_id,
        "steam_persona": persona,
        "owned_count": len(owned_map),
        "wishlist_count": len(wishlist_ids),
        "privacy_warning": privacy_warning and not owned_map and not wishlist_ids,
    }


# -------------------- VINCULAR STEAM (OPENID 2.0) --------------------

@router.get("/link")
def steam_link_start(request: Request):
    require_user(request)
    base = _base_url()
    params = urllib.parse.urlencode({
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "checkid_setup",
        "openid.return_to": f"{base}/api/steam/callback",
        "openid.realm": f"{base}/",
        "openid.identity": "http://specs.openid.net/auth/2.0/identifier_select",
        "openid.claimed_id": "http://specs.openid.net/auth/2.0/identifier_select",
    })
    return RedirectResponse(url=f"{STEAM_OPENID_URL}?{params}", status_code=302)


@router.get("/callback")
def steam_link_callback(request: Request):
    user = require_user(request)
    params = dict(request.query_params)
    if params.get("openid.mode") != "id_res":
        return RedirectResponse(url="/profile?steam=cancelled", status_code=302)

    verify_params = {k: v for k, v in params.items() if k.startswith("openid.")}
    verify_params["openid.mode"] = "check_authentication"
    encoded = urllib.parse.urlencode(verify_params).encode("utf-8")

    req = urllib.request.Request(
        STEAM_OPENID_URL,
        data=encoded,
        headers={**HTTP_HEADERS, "Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return RedirectResponse(url="/profile?steam=error", status_code=302)

    if "is_valid:true" not in body:
        return RedirectResponse(url="/profile?steam=invalid", status_code=302)

    claimed = params.get("openid.claimed_id", "")
    m = re.search(r"https?://steamcommunity\.com/openid/id/(\d+)$", claimed)
    if not m:
        return RedirectResponse(url="/profile?steam=invalid", status_code=302)

    steam_id = m.group(1)
    try:
        _sync_user_steam_data(user["id"], steam_id)
    except Exception:
        return RedirectResponse(url="/profile?steam=conflict", status_code=302)

    return RedirectResponse(url="/profile?steam=linked", status_code=302)


@router.post("/sync")
def steam_sync_now(request: Request):
    user = require_user(request)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT steam_id FROM users WHERE id = %s", (user["id"],))
        row = cur.fetchone()
    if not row or not row["steam_id"]:
        raise HTTPException(status_code=400, detail="Vincule sua conta Steam primeiro.")
    return _sync_user_steam_data(user["id"], row["steam_id"])


@router.delete("/unlink")
def steam_unlink(request: Request):
    user = require_user(request)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET steam_id = NULL, steam_persona = NULL, steam_synced_at = NULL WHERE id = %s",
                (user["id"],),
            )
            cur.execute("DELETE FROM user_steam_games WHERE user_id = %s", (user["id"],))
        conn.commit()
    return {"ok": True}


# -------------------- SUPER PROMOÇÕES PERSONALIZADAS --------------------

@router.get("/deals/me")
def get_my_steam_deals(request: Request):
    user = require_user(request)

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT steam_id, steam_persona, steam_synced_at FROM users WHERE id = %s",
            (user["id"],),
        )
        u_steam = cur.fetchone()
        if not u_steam or not u_steam["steam_id"]:
            return {"linked": False, "wishlist_deals": [], "featured_deals": [], "owned_count": 0, "wishlist_count": 0}

        cur.execute(
            "SELECT appid, name, is_owned, is_wishlisted FROM user_steam_games WHERE user_id = %s",
            (user["id"],),
        )
        rows = cur.fetchall()

        cur.execute("SELECT steam_appid, slug, title FROM games WHERE steam_appid IS NOT NULL")
        local_games = {int(r["steam_appid"]): r for r in cur.fetchall()}

    owned_ids = {int(r["appid"]) for r in rows if r["is_owned"]}
    wishlist_rows = [r for r in rows if r["is_wishlisted"] and int(r["appid"]) not in owned_ids]

    wl_appids = [int(r["appid"]) for r in wishlist_rows[:80]]
    wl_prices = _fetch_prices_brl(wl_appids) if wl_appids else {}

    wishlist_deals = []
    names_to_cache = []
    for r in wishlist_rows:
        aid = int(r["appid"])
        pr = wl_prices.get(aid)
        if not pr or pr["discount_percent"] < 20:
            continue
        local = local_games.get(aid)
        resolved_name = (local["title"] if local else r["name"])
        if not resolved_name:
            resolved_name = _fetch_app_name(aid)
            if resolved_name:
                names_to_cache.append((resolved_name, user["id"], aid))
        wishlist_deals.append({
            "appid": aid,
            "name": resolved_name or f"Steam App #{aid}",
            "game_slug": local["slug"] if local else None,
            "discount_percent": pr["discount_percent"],
            "initial_price": pr["initial_price"],
            "final_price": pr["final_price"],
            "image": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{aid}/header.jpg",
            "store_url": f"https://store.steampowered.com/app/{aid}/",
        })

    if names_to_cache:
        with get_conn() as conn:
            with conn.cursor() as cur:
                for title, uid, aid in names_to_cache:
                    cur.execute(
                        "UPDATE user_steam_games SET name = %s WHERE user_id = %s AND appid = %s",
                        (title, uid, aid),
                    )
            conn.commit()

    wishlist_deals.sort(key=lambda x: (-x["discount_percent"], x["final_price"]))

    featured = []
    for d in _fetch_featured_specials():
        if d["appid"] in owned_ids or d["discount_percent"] < 40:
            continue
        local = local_games.get(d["appid"])
        d["game_slug"] = local["slug"] if local else None
        featured.append(d)
    featured.sort(key=lambda x: -x["discount_percent"])

    return {
        "linked": True,
        "steam_id": u_steam["steam_id"],
        "steam_persona": u_steam["steam_persona"],
        "steam_synced_at": u_steam["steam_synced_at"],
        "owned_count": len(owned_ids),
        "wishlist_count": len(wishlist_rows),
        "wishlist_deals": wishlist_deals[:12],
        "featured_deals": featured[:8],
    }


# -------------------- BOT DE PROMOÇÕES DA STEAM (TUNEBOT) --------------------

def _get_or_create_bot_user(cur) -> int:
    cur.execute(
        """
        INSERT INTO users (provider, provider_id, username, bio)
        VALUES ('bot', 'tunebot-steam', 'TuneBot', 'Bot oficial de super promoções da Steam')
        ON CONFLICT (provider, provider_id) DO UPDATE SET username = EXCLUDED.username
        RETURNING id
        """
    )
    return cur.fetchone()["id"]


def run_steam_promo_bot(min_discount: int = 50, max_posts: int = 4) -> dict:
    """Busca super promoções na Steam e publica na aba Promoções de Jogos sem duplicar."""
    candidates: dict[int, dict] = {}

    for d in _fetch_featured_specials():
        if d["discount_percent"] >= min_discount:
            candidates[d["appid"]] = d

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT slug, title, steam_appid FROM games WHERE steam_appid IS NOT NULL")
        local_rows = cur.fetchall()

    local_by_appid = {int(r["steam_appid"]): r for r in local_rows}
    catalog_prices = _fetch_prices_brl(list(local_by_appid.keys()))
    for aid, pr in catalog_prices.items():
        if pr["discount_percent"] >= min_discount:
            g = local_by_appid[aid]
            candidates[aid] = {
                "appid": aid,
                "name": g["title"],
                "game_slug": g["slug"],
                "discount_percent": pr["discount_percent"],
                "initial_price": pr["initial_price"],
                "final_price": pr["final_price"],
                "image": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{aid}/header.jpg",
                "store_url": f"https://store.steampowered.com/app/{aid}/",
            }

    ranked = sorted(candidates.values(), key=lambda x: (-x["discount_percent"], x["final_price"]))
    cutoff = datetime.utcnow() - timedelta(days=7)
    created_posts = []

    with get_conn() as conn:
        with conn.cursor() as cur:
            bot_uid = _get_or_create_bot_user(cur)

            for deal in ranked:
                if len(created_posts) >= max_posts:
                    break
                ext_id = str(deal["appid"])
                cur.execute(
                    "SELECT posted_at FROM bot_posted_deals WHERE source = 'steam' AND external_id = %s",
                    (ext_id,),
                )
                prev = cur.fetchone()
                if prev and prev["posted_at"] and prev["posted_at"] > cutoff:
                    continue

                slug = deal.get("game_slug") or (local_by_appid[deal["appid"]]["slug"] if deal["appid"] in local_by_appid else None)
                price_fmt = f"R$ {deal['final_price']:.2f}".replace(".", ",")
                old_fmt = f"R$ {deal['initial_price']:.2f}".replace(".", ",")
                title = f"[{deal['discount_percent']}% OFF] {deal['name']} por {price_fmt} na Steam"
                body_lines = [
                    f"Super promoção detectada na Steam: de {old_fmt} por {price_fmt} ({deal['discount_percent']}% de desconto).",
                    "Você pode testar se o jogo roda no seu PC antes de comprar!",
                ]

                preview = {
                    "url": deal["store_url"],
                    "domain": "store.steampowered.com",
                    "site_name": "Steam",
                    "title": f"{deal['name']} (-{deal['discount_percent']}%)",
                    "description": f"De {old_fmt} por {price_fmt} na Steam Store.",
                    "image": deal["image"],
                }

                cur.execute(
                    """
                    INSERT INTO forum_posts
                        (user_id, post_type, promo_kind, steam_appid, game_slug, title, body,
                         promo_url, promo_price, promo_store, link_preview_json)
                    VALUES (%s, 'promo', 'game', %s, %s, %s, %s, %s, %s, 'Steam', %s)
                    RETURNING id
                    """,
                    (
                        bot_uid,
                        deal["appid"],
                        slug,
                        title[:180],
                        "\n".join(body_lines),
                        deal["store_url"],
                        deal["final_price"],
                        Json(preview),
                    ),
                )
                post_id = cur.fetchone()["id"]
                notify_promo_matches(
                    cur=cur,
                    post_id=post_id,
                    author_id=bot_uid,
                    promo_kind="game",
                    title=title[:180],
                    body="\n".join(body_lines),
                    promo_price=deal["final_price"],
                    steam_appid=deal["appid"],
                    link_preview=preview,
                )

                cur.execute(
                    """
                    INSERT INTO bot_posted_deals (source, external_id, post_id, discount_percent, final_price, posted_at)
                    VALUES ('steam', %s, %s, %s, %s, NOW())
                    ON CONFLICT (source, external_id) DO UPDATE SET
                        post_id = EXCLUDED.post_id,
                        discount_percent = EXCLUDED.discount_percent,
                        final_price = EXCLUDED.final_price,
                        posted_at = NOW()
                    """,
                    (ext_id, post_id, deal["discount_percent"], deal["final_price"]),
                )
                created_posts.append({"post_id": post_id, "title": title})
        conn.commit()

    return {"posted": len(created_posts), "items": created_posts}


@router.post("/bot/run")
def trigger_steam_bot(
    request: Request,
    min_discount: int = Query(50, ge=10, le=95),
    max_posts: int = Query(4, ge=1, le=10),
):
    require_user(request)
    return run_steam_promo_bot(min_discount=min_discount, max_posts=max_posts)

@router.get("/library/me")
def get_my_steam_library(request: Request):
    user = require_user(request)

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT steam_id, steam_persona, steam_synced_at FROM users WHERE id = %s",
            (user["id"],),
        )
        u_steam = cur.fetchone()
        if not u_steam or not u_steam["steam_id"]:
            return {
                "linked": False,
                "owned": [],
                "wishlist": [],
                "owned_appids": [],
                "wishlist_appids": [],
            }

        cur.execute(
            """
            SELECT appid, name, playtime_minutes, is_owned, is_wishlisted
            FROM user_steam_games
            WHERE user_id = %s
            ORDER BY playtime_minutes DESC, COALESCE(name, '') ASC
            """,
            (user["id"],),
        )
        rows = cur.fetchall()

        cur.execute("SELECT steam_appid, slug, title FROM games WHERE steam_appid IS NOT NULL")
        local_games = {int(r["steam_appid"]): r for r in cur.fetchall()}

    owned = []
    wishlist = []
    owned_ids = set()

    for r in rows:
        aid = int(r["appid"])
        if not r["is_owned"]:
            continue
        owned_ids.add(aid)
        local = local_games.get(aid)
        owned.append({
            "appid": aid,
            "name": (local["title"] if local else r["name"]) or f"Steam App #{aid}",
            "game_slug": local["slug"] if local else None,
            "playtime_hours": round((r["playtime_minutes"] or 0) / 60.0, 1),
            "image": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{aid}/header.jpg",
            "store_url": f"https://store.steampowered.com/app/{aid}/",
        })

    for r in rows:
        aid = int(r["appid"])
        if not r["is_wishlisted"] or aid in owned_ids:
            continue
        local = local_games.get(aid)
        wishlist.append({
            "appid": aid,
            "name": (local["title"] if local else r["name"]) or f"Steam App #{aid}",
            "game_slug": local["slug"] if local else None,
            "image": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{aid}/header.jpg",
            "store_url": f"https://store.steampowered.com/app/{aid}/",
        })

    return {
        "linked": True,
        "steam_persona": u_steam["steam_persona"],
        "owned": owned,
        "wishlist": wishlist,
        "owned_appids": [x["appid"] for x in owned],
        "wishlist_appids": [x["appid"] for x in wishlist],
    }
