import html as html_lib
import os
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from fastapi import APIRouter, Query, Request
from psycopg2.extras import Json

from web.db import get_conn
from web.services.auth import require_user
from web.services.notifications import notify_promo_matches

router = APIRouter(prefix="/api/promos/hardware", tags=["hardware-promos"])

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}

DEFAULT_TELEGRAM_CHANNELS = (
    "peperaiohardware",
    "mmpromo",
    "tosemkit",
    "tecnoarthardware",
    "pcbuildwizard",
)

KABUM_AWIN_MERCHANT_ID = "17729"

ALLOWED_STORE_DOMAINS = (
    "mercadolivre.com.br",
    "mercadolibre.com",
    "meli.la",
    "kabum.com.br",
    "pichau.com.br",
    "terabyteshop.com.br",
    "amazon.com.br",
    "amzn.to",
    "magazineluiza.com.br",
    "magalu.com.br",
    "shopee.com.br",
    "s.shopee.com.br",
    "patoloco.com.br",
    "gkinfostore.com.br",
    "gigantec.com.br",
    "aliexpress.com",
)

NON_PRODUCT_PATH_PATTERNS = (
    r"^/?$",
    r"^/m/",
    r"^/cupons?",
    r"^/ofertas?/?$",
    r"^/promocoes/?$",
    r"^/flash_sale",
    r"^/cart",
    r"^/login",
    r"^/buyer/login",
)

IGNORED_TG_LINK_HOSTS = (
    "t.me",
    "telegram.me",
    "telegram.org",
    "youtube.com",
    "youtu.be",
    "instagram.com",
    "twitter.com",
    "x.com",
    "discord.gg",
    "discord.com",
    "chat.whatsapp.com",
    "whatsapp.com",
    "twitch.tv",
    "tiktok.com",
)

HARDWARE_CATEGORIES = {
    "GPU": (
        "placa de video", "rtx ", "gtx ", "rx 5", "rx 6", "rx 7", "rx 9", "radeon",
        "geforce", "arc a", "arc b",
    ),
    "CPU": (
        "processador", "ryzen 5", "ryzen 7", "ryzen 9", "core i3", "core i5",
        "core i7", "core i9", "core ultra",
    ),
    "SSD": ("ssd ", "nvme", "m.2", "kingston nv", "wd black", "wd green", "lexar nm"),
    "RAM": ("memoria ram", "ddr4", "ddr5", "3200mhz", "3600mhz", "5600mhz", "6000mhz"),
    "MOBO": ("placa mae", "placa-mae", "b550", "b450", "a520", "b650", "b760", "h610", "x670", "x870", "z790"),
}

BLOCKED_KEYWORDS = (
    "gabinete", "notebook", "laptop", "pc gamer completo", "computador completo",
    "celular", "smartphone", "tablet", "tv ", "smart tv", "geladeira",
    "air fryer", "fritadeira", "cafeteira", "liquidificador", "batedeira",
    "aspirador", "ventilador", "ar condicionado", "microondas", "micro-ondas",
    "secador", "chapinha", "ferro de passar", "sanduicheira", "grill",
    "cadeira", "mesa ", "fone ", "headset", "mouse ", "teclado ", "microfone",
    "cabo ", "adaptador", "suporte ", "pasta termica", "hub usb", "pen drive",
    "smartwatch", "relogio", "controle ", "joystick",
)

STORE_PREFIX_RE = re.compile(
    r"^(?:terabyte|kabum!?|pichau|mercado\s+livre|amazon|magalu|shopee|patoloco|gk\s+info|gigantec|aliexpress)\s*[-:|]\s*",
    flags=re.IGNORECASE,
)


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def _norm(text: str | None) -> str:
    raw = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9.\-+]+", " ", raw).strip()


def _get_telegram_channels() -> list[str]:
    raw = _env("TELEGRAM_PROMO_CHANNELS")
    if raw:
        items = [
            c.strip().lstrip("@").replace("https://t.me/s/", "").replace("https://t.me/", "").strip("/")
            for c in raw.split(",")
        ]
        return [c for c in items if c]
    return list(DEFAULT_TELEGRAM_CHANNELS)


def is_mercadolivre_url(url: str) -> bool:
    if not url:
        return False
    host = urllib.parse.urlparse(url).netloc.lower()
    return any(d in host for d in ("mercadolivre.com.br", "mercadolibre.com", "meli.la"))


def is_amazon_url(url: str) -> bool:
    if not url:
        return False
    host = urllib.parse.urlparse(url).netloc.lower()
    return any(d in host for d in ("amazon.com.br", "amzn.to"))


def is_kabum_url(url: str) -> bool:
    if not url:
        return False
    host = urllib.parse.urlparse(url).netloc.lower()
    return "kabum.com.br" in host


def is_terabyte_url(url: str) -> bool:
    if not url:
        return False
    host = urllib.parse.urlparse(url).netloc.lower()
    return "terabyteshop.com.br" in host


def apply_affiliate_params(url: str) -> tuple[str, bool]:
    """
    Remove rastreamento de terceiros e injeta os parâmetros de afiliado configurados no .env.
    Retorna (url_final, monetizado).
    """
    if not url:
        return url, False

    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)

    # 1. Mercado Livre
    if is_mercadolivre_url(url):
        for k in list(qs.keys()):
            if k.startswith("utm_") or k in ("matt_word", "matt_tool", "forceInApp", "ref", "pdp_filters", "tracking_id"):
                qs.pop(k, None)
        matt_word = _env("ML_AFFILIATE_WORD")
        matt_tool = _env("ML_AFFILIATE_TOOL")
        if matt_word and matt_tool:
            qs["matt_word"] = [matt_word]
            qs["matt_tool"] = [matt_tool]
            clean = urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True), fragment=""))
            return clean, True
        return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True), fragment="")), False

    # 2. Amazon Brasil
    if is_amazon_url(url):
        for k in list(qs.keys()):
            if k.startswith("utm_") or k in ("tag", "linkCode", "camp", "creative", "creativeASIN", "ascsubtag", "th", "psc"):
                qs.pop(k, None)
        amz_tag = _env("AMAZON_AFFILIATE_TAG")
        if amz_tag:
            qs["tag"] = [amz_tag]
            clean = urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True), fragment=""))
            return clean, True
        return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True), fragment="")), False

    # 3. KaBuM! (via Awin)
    if is_kabum_url(url):
        for k in list(qs.keys()):
            if k.startswith("utm_") or k in ("awc", "gclid", "fbclid"):
                qs.pop(k, None)
        clean_kabum = urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True), fragment=""))
        awin_pub_id = _env("AWIN_PUBLISHER_ID")
        if awin_pub_id:
            encoded_dest = urllib.parse.quote(clean_kabum, safe="")
            awin_url = (
                f"https://www.awin1.com/cread.php?awinmid={KABUM_AWIN_MERCHANT_ID}"
                f"&awinaffid={urllib.parse.quote(awin_pub_id)}&ued={encoded_dest}"
            )
            return awin_url, True
        return clean_kabum, False

    # 4. Terabyte
    if is_terabyte_url(url):
        for k in list(qs.keys()):
            if k.startswith("utm_") or k in ("p", "gclid", "fbclid"):
                qs.pop(k, None)
        tb_partner = _env("TERABYTE_PARTNER_ID")
        if tb_partner:
            qs["p"] = [tb_partner]
            clean = urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True), fragment=""))
            return clean, True
        return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(qs, doseq=True), fragment="")), False

    return url, False


def apply_ml_affiliate_params(url: str) -> str:
    """Alias retrocompatível para chamadas existentes no forum.py."""
    final_url, _ = apply_affiliate_params(url)
    return final_url


def _is_allowed_store_url(url: str) -> bool:
    if not url or not url.startswith(("http://", "https://")):
        return False
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower().replace("www.", "")
    if not any(host == dom or host.endswith("." + dom) for dom in ALLOWED_STORE_DOMAINS):
        return False

    path = (parsed.path or "/").lower()
    if re.search(r"\.(?:jpg|jpeg|png|webp|gif|svg|css|js|ico|woff2?)(?:$|\?)", path):
        return False
    if any(re.search(pat, path) for pat in NON_PRODUCT_PATH_PATTERNS):
        return False
    return True


def _unwrap_affiliate_redirect(url: str) -> str:
    """Extrai a URL real da loja se o redirecionamento parar num wrapper da Awin."""
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()
    if "awin1.com" in host:
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("ued"):
            return urllib.parse.unquote(qs["ued"][0])
    return url


def _resolve_final_url(url: str) -> str:
    """Segue redirecionamentos de encurtadores (meli.la, amzn.to, tidd.ly, etc.) até a URL real da loja."""
    if not url:
        return url
    req = urllib.request.Request(url, headers=HTTP_HEADERS, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            resolved = resp.geturl() or url
    except urllib.error.HTTPError as exc:
        resolved = exc.geturl() or url
    except Exception:
        resolved = url
    return _unwrap_affiliate_redirect(resolved)


def _detect_store_name(url: str) -> tuple[str, str]:
    # Se for deep link da Awin, inspeciona o destino em ued= para identificar a loja
    parsed = urllib.parse.urlparse(url)
    if "awin1.com" in parsed.netloc.lower():
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("ued"):
            url = urllib.parse.unquote(qs["ued"][0])

    host = urllib.parse.urlparse(url).netloc.lower().replace("www.", "")
    if "mercadolivre" in host or "mercadolibre" in host or "meli.la" in host:
        return "Mercado Livre", "mercadolivre.com.br"
    if "kabum" in host:
        return "KaBuM!", "kabum.com.br"
    if "pichau" in host:
        return "Pichau", "pichau.com.br"
    if "terabyteshop" in host:
        return "Terabyte", "terabyteshop.com.br"
    if "amazon" in host or "amzn.to" in host:
        return "Amazon", "amazon.com.br"
    if "magazineluiza" in host or "magalu" in host:
        return "Magalu", "magazineluiza.com.br"
    if "shopee" in host:
        return "Shopee", "shopee.com.br"
    if "patoloco" in host:
        return "Patoloco", "patoloco.com.br"
    if "gkinfostore" in host:
        return "GK Info", "gkinfostore.com.br"
    if "gigantec" in host:
        return "Gigantec", "gigantec.com.br"
    if "aliexpress" in host:
        return "AliExpress", "aliexpress.com"
    return (host.split(".")[0].capitalize() if host else "Loja"), (host or "loja")


def _classify_hardware(text: str, wishlist_terms: list[str]) -> str | None:
    norm_t = f" {_norm(text)} "
    for bad in BLOCKED_KEYWORDS:
        if bad in norm_t:
            return None

    for term in wishlist_terms:
        tokens = [tok for tok in _norm(term).split() if len(tok) >= 2]
        if tokens and all(tok in norm_t for tok in tokens[:3]):
            return "WISHLIST"

    if " fonte " in norm_t and " sem fonte " not in norm_t and any(
        k in norm_t
        for k in (
            "atx", "80 plus", "80plus", "pfc", "modular", "bronze", "gold", "silver",
            "500w", "550w", "600w", "650w", "700w", "750w", "850w", "1000w",
        )
    ):
        return "PSU"

    for cat, keywords in HARDWARE_CATEGORIES.items():
        if any(kw in norm_t for kw in keywords):
            return cat
    return None


def _parse_all_brl_prices(text: str) -> list[float]:
    values: list[float] = []
    for m in re.finditer(r"R\$\s*([\d\.]+,\d{2}|\d[\d\.]*)", text or ""):
        raw = m.group(1).replace(".", "").replace(",", ".")
        try:
            val = round(float(raw), 2)
            if 80.0 <= val <= 50000.0:
                values.append(val)
        except Exception:
            continue
    return values


def _extract_coupon(text: str) -> str | None:
    m = re.search(
        r"(?:cupom|c[óo]digo)\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_]{3,24})",
        text or "",
        flags=re.IGNORECASE,
    )
    if not m:
        return None
    code = m.group(1).strip().upper()
    if code in ("NO", "NA", "DE", "DO", "DA", "LINK", "SITE", "APP", "AQUI"):
        return None
    return code


def _clean_line(line: str) -> str:
    s = re.sub(r"https?://\S+", "", line or "")
    s = re.sub(r"^[\W_]+", "", s, flags=re.UNICODE)
    s = STORE_PREFIX_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _extract_title_from_message(lines: list[str]) -> str:
    skip_starts = (
        "r$", "por ", "de ", "cupom", "link", "compre", "oferta", "promo",
        "frete", "parcel", "menor pre", "corre", "aproveite", "use o cupom",
    )
    for raw_line in lines:
        cleaned = _clean_line(raw_line)
        if len(cleaned) < 10:
            continue
        low = cleaned.lower()
        if any(low.startswith(pref) for pref in skip_starts):
            continue
        return cleaned[:140]

    for raw_line in lines:
        cleaned = _clean_line(raw_line)
        if len(cleaned) >= 6:
            return cleaned[:140]
    return ""


def _fetch_html(url: str, max_bytes: int = 1_500_000, timeout: int = 10) -> str:
    req = urllib.request.Request(url, headers=HTTP_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(max_bytes).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _fetch_telegram_channel_promos(channel: str, wishlist_terms: list[str]) -> list[dict]:
    """Lê as mensagens públicas mais recentes de https://t.me/s/<channel>."""
    url = f"https://t.me/s/{urllib.parse.quote(channel)}"
    page_html = _fetch_html(url)
    if not page_html or "tgme_widget_message" not in page_html:
        return []

    blocks = re.split(r'(?=<div class="tgme_widget_message_wrap\b)', page_html)
    deals: list[dict] = []

    for block in blocks:
        post_m = re.search(r'data-post="([^"]+)"', block)
        if not post_m:
            continue
        data_post = post_m.group(1).strip()

        text_m = re.search(
            r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
            block,
            flags=re.DOTALL | re.IGNORECASE,
        )
        if not text_m:
            continue

        raw_msg_html = text_m.group(1)
        hrefs = re.findall(r'href="(https?://[^"]+)"', raw_msg_html, flags=re.IGNORECASE)
        candidate_links: list[str] = []
        for h in hrefs:
            clean_h = html_lib.unescape(h).strip()
            host = urllib.parse.urlparse(clean_h).netloc.lower().replace("www.", "")
            if not host or any(host == ig or host.endswith("." + ig) for ig in IGNORED_TG_LINK_HOSTS):
                continue
            candidate_links.append(clean_h)

        if not candidate_links:
            continue

        plain_text = re.sub(r"<br\s*/?>", "\n", raw_msg_html, flags=re.IGNORECASE)
        plain_text = html_lib.unescape(re.sub(r"<[^>]+>", " ", plain_text))
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in plain_text.splitlines() if ln.strip()]
        full_text = " ".join(lines)

        title = _extract_title_from_message(lines)
        if len(title) < 8:
            continue

        category = _classify_hardware(title, wishlist_terms) or _classify_hardware(full_text[:250], wishlist_terms)
        if not category:
            continue

        prices = _parse_all_brl_prices(full_text)
        if not prices:
            continue
        price = min(prices)

        coupon = _extract_coupon(full_text)

        img_m = re.search(
            r'class="[^"]*(?:tgme_widget_message_photo_wrap|link_preview_image)[^"]*"[^>]*style="[^"]*background-image:url\(\'?(https?://[^\'")]+)\'?\)',
            block,
            flags=re.IGNORECASE,
        )
        image = html_lib.unescape(img_m.group(1)) if img_m else None

        deals.append({
            "external_id": f"tg-{data_post.lower()}",
            "channel": channel,
            "title": title,
            "final_price": price,
            "coupon": coupon,
            "candidate_links": list(dict.fromkeys(candidate_links)),
            "image": image,
            "category": category,
        })

    deals.reverse()
    return deals


def _get_or_create_bot_user(cur) -> int:
    cur.execute(
        """
        INSERT INTO users (provider, provider_id, username, bio)
        VALUES ('bot', 'tunebot-steam', 'TuneBot', 'Bot oficial de promoções de jogos e hardware')
        ON CONFLICT (provider, provider_id) DO UPDATE SET username = EXCLUDED.username
        RETURNING id
        """
    )
    return cur.fetchone()["id"]


def _load_wishlist_terms(cur) -> list[str]:
    cur.execute("SELECT DISTINCT target_name FROM user_wishlist WHERE notify_deals = TRUE LIMIT 30")
    return [row["target_name"].strip() for row in cur.fetchall() if row.get("target_name")]


def run_hardware_promo_bot(max_posts: int = 3, only_monetized: bool = False) -> dict:
    """Busca ofertas de hardware no Telegram, aplica links de afiliado (ML, Amazon, KaBuM!, Terabyte) e publica no fórum."""
    cutoff = datetime.utcnow() - timedelta(days=7)
    created_posts = []
    channels = _get_telegram_channels()

    with get_conn() as conn, conn.cursor() as cur:
        wishlist_terms = _load_wishlist_terms(cur)

    raw_candidates: list[dict] = []
    channel_stats: dict[str, int] = {}
    for ch in channels:
        found = _fetch_telegram_channel_promos(ch, wishlist_terms)
        channel_stats[ch] = len(found)
        raw_candidates.extend(found)

    candidates: list[dict] = []
    seen_final_urls: set[str] = set()

    for d in raw_candidates:
        resolved_store_url = ""
        for raw_link in d["candidate_links"]:
            final_url = _resolve_final_url(raw_link)
            if _is_allowed_store_url(final_url):
                resolved_store_url = final_url
                break

        if not resolved_store_url:
            continue

        dedup_key = resolved_store_url.split("?")[0].lower()
        if dedup_key in seen_final_urls:
            continue
        seen_final_urls.add(dedup_key)

        aff_url, is_monetized = apply_affiliate_params(resolved_store_url)
        if only_monetized and not is_monetized:
            continue

        store_name, domain = _detect_store_name(resolved_store_url)
        # Regras KaBuM!/Awin: não divulgar cupons não autorizados pela rede
        safe_coupon = None if store_name == "KaBuM!" else d.get("coupon")

        d["url"] = aff_url
        d["store"] = store_name
        d["domain"] = domain
        d["is_monetized"] = is_monetized
        d["coupon"] = safe_coupon
        candidates.append(d)

    # Prioriza ofertas já monetizadas (ML, Amazon, etc.) e itens da wishlist
    candidates.sort(key=lambda x: (0 if x["is_monetized"] else 1, 0 if x["category"] == "WISHLIST" else 1))

    with get_conn() as conn:
        with conn.cursor() as cur:
            bot_uid = _get_or_create_bot_user(cur)

            for deal in candidates:
                if len(created_posts) >= max_posts:
                    break

                ext_id = deal["external_id"]
                cur.execute(
                    "SELECT posted_at FROM bot_posted_deals WHERE source = 'hardware_tg' AND external_id = %s",
                    (ext_id,),
                )
                prev = cur.fetchone()
                if prev and prev["posted_at"] and prev["posted_at"] > cutoff:
                    continue

                price_fmt = f"R$ {deal['final_price']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                title = f"{deal['title'][:120]} por {price_fmt} ({deal['store']})"[:180]
                base_url_check = deal["url"].split("?")[0]

                cur.execute(
                    """
                    SELECT 1 FROM forum_posts
                    WHERE post_type = 'promo'
                      AND created_at > %s
                      AND (
                        SPLIT_PART(COALESCE(promo_url, ''), '?', 1) = %s
                        OR LOWER(title) = LOWER(%s)
                      )
                    LIMIT 1
                    """,
                    (cutoff, base_url_check, title),
                )
                if cur.fetchone():
                    continue

                coupon_line = f"\nCupom informado: {deal['coupon']}" if deal.get("coupon") else ""
                body = (
                    f"Oferta de hardware ({deal['category']}) encontrada por {price_fmt} na {deal['store']}."
                    f"{coupon_line}\n"
                    "Oferta válida enquanto durarem os estoques. Confira o frete e a compatibilidade com o seu PC."
                )

                preview = {
                    "url": deal["url"],
                    "domain": deal["domain"],
                    "site_name": deal["store"],
                    "title": deal["title"][:200],
                    "description": f"Por {price_fmt} na {deal['store']}." + (f" Cupom: {deal['coupon']}" if deal.get("coupon") else ""),
                    "image": deal["image"],
                }

                cur.execute(
                    """
                    INSERT INTO forum_posts
                        (user_id, post_type, promo_kind, title, body,
                         promo_url, promo_price, promo_store, link_preview_json)
                    VALUES (%s, 'promo', 'hardware', %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        bot_uid,
                        title,
                        body,
                        deal["url"],
                        deal["final_price"],
                        deal["store"],
                        Json(preview),
                    ),
                )
                post_id = cur.fetchone()["id"]

                notify_promo_matches(
                    cur=cur,
                    post_id=post_id,
                    author_id=bot_uid,
                    promo_kind="hardware",
                    title=title,
                    body=body,
                    promo_price=deal["final_price"],
                    link_preview=preview,
                )

                cur.execute(
                    """
                    INSERT INTO bot_posted_deals (source, external_id, post_id, discount_percent, final_price, posted_at)
                    VALUES ('hardware_tg', %s, %s, 0, %s, NOW())
                    ON CONFLICT (source, external_id) DO UPDATE SET
                        post_id = EXCLUDED.post_id,
                        final_price = EXCLUDED.final_price,
                        posted_at = NOW()
                    """,
                    (ext_id, post_id, deal["final_price"]),
                )
                created_posts.append({
                    "post_id": post_id,
                    "title": title,
                    "store": deal["store"],
                    "url": deal["url"],
                    "is_monetized": deal["is_monetized"],
                    "channel": deal["channel"],
                })
        conn.commit()

    return {
        "posted": len(created_posts),
        "hardware_candidates": len(candidates),
        "channel_stats": channel_stats,
        "items": created_posts,
    }


@router.post("/bot/run")
def trigger_hardware_bot(
    request: Request,
    max_posts: int = Query(3, ge=1, le=10),
    only_monetized: bool = Query(False),
):
    require_user(request)
    return run_hardware_promo_bot(max_posts=max_posts, only_monetized=only_monetized)
