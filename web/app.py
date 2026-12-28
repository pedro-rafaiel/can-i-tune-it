import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from web.db import get_conn
from web.schemas import (
    AnalyzeLogRequest,
    DetectGpuRequest,
    EvaluateRequest,
    RigConfig,
    ScannerResolveRequest,
)
from web.services.auth import router as auth_router
from web.services.evaluator import evaluate_game_for_rig, run_single_evaluation
from web.services.forum import router as forum_router
from web.services.hardware_promo_bot import router as hw_promo_router, run_hardware_promo_bot
from web.services.log_analyzer import analyze_telemetry_log
from web.services.notifications import router as notifications_router
from web.services.profile import router as profile_router
from web.services.steam_importer import import_steam_game, search_steam_store
from web.services.steam_integration import router as steam_router, run_steam_promo_bot

logger = logging.getLogger("uvicorn.error")


async def _steam_bot_loop():
    interval_hours = max(1.0, float(os.getenv("STEAM_BOT_INTERVAL_HOURS", "6")))
    min_discount = int(os.getenv("STEAM_BOT_MIN_DISCOUNT", "50"))
    max_posts = int(os.getenv("STEAM_BOT_MAX_POSTS", "3"))

    await asyncio.sleep(15)

    while True:
        try:
            result = await asyncio.to_thread(
                run_steam_promo_bot,
                min_discount=min_discount,
                max_posts=max_posts,
            )
            if result.get("posted", 0) > 0:
                logger.info("[TuneBot] %s novas promoções da Steam publicadas.", result["posted"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[TuneBot] Falha ao buscar promoções da Steam: %s", exc)

        await asyncio.sleep(interval_hours * 3600)


async def _hardware_bot_loop():
    interval_hours = max(1.0, float(os.getenv("HW_BOT_INTERVAL_HOURS", "6")))
    max_posts = int(os.getenv("HW_BOT_MAX_POSTS", "3"))
    only_monetized = os.getenv("HW_BOT_ONLY_MONETIZED", "false").lower() in ("1", "true", "yes")

    await asyncio.sleep(35)

    while True:
        try:
            result = await asyncio.to_thread(
                run_hardware_promo_bot,
                max_posts=max_posts,
                only_monetized=only_monetized,
            )
            if result.get("posted", 0) > 0:
                logger.info("[TuneBot-HW] %s novas promoções de peças publicadas.", result["posted"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[TuneBot-HW] Falha ao buscar promoções de peças: %s", exc)

        await asyncio.sleep(interval_hours * 3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    steam_task = None
    hw_task = None
    if os.getenv("STEAM_BOT_ENABLED", "true").lower() in ("1", "true", "yes"):
        steam_task = asyncio.create_task(_steam_bot_loop())
    if os.getenv("HW_BOT_ENABLED", "true").lower() in ("1", "true", "yes"):
        hw_task = asyncio.create_task(_hardware_bot_loop())
    try:
        yield
    finally:
        for task in (steam_task, hw_task):
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass


app = FastAPI(title="Can I Tune It API", lifespan=lifespan)
STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(auth_router)
app.include_router(forum_router)
app.include_router(profile_router)
app.include_router(steam_router)
app.include_router(notifications_router)
app.include_router(hw_promo_router)

GPU_VARIANT_TOKENS = {"ti", "super", "xt", "xtx", "gre", "se", "le", "max", "pro"}

AMD_IGPU_BY_CPU = [
    (re.compile(r"\b(8700g|7840\w*|7940\w*|8840\w*|8845\w*|8945\w*|z1\s*extreme)\b", re.I), "Radeon 780M"),
    (re.compile(r"\b(8600g|7640\w*|8640\w*|8645\w*)\b", re.I), "Radeon 760M"),
    (re.compile(r"\b(8500g|7540\w*|7440\w*)\b", re.I), "Radeon 740M"),
    (re.compile(r"\b(6800\w*|6900\w*|6980\w*|7735\w*)\b", re.I), "Radeon 680M"),
    (re.compile(r"\b(6600\w*|7535\w*)\b", re.I), "Radeon 660M"),
    (re.compile(r"\b(7320u|7520u|7220u)\b", re.I), "Radeon 610M"),
    (re.compile(r"\b(5700g|5700ge|5700u|5800u|5800h\w*|5825u|5900h\w*|5980h\w*|4700g|4800u|4800h|4900h|7730u)\b", re.I), "Radeon Vega 8"),
    (re.compile(r"\b(5600g|5600ge|5500u|5600u|5600h\w*|5625u|4600g|4600u|4600h|4700u|7530u)\b", re.I), "Radeon Vega 7"),
    (re.compile(r"\b(5300g|5300u|5425u|4300g|4500u|7330u)\b", re.I), "Radeon Vega 6"),
    (re.compile(r"\b(3400g|2400g)\b", re.I), "Radeon RX Vega 11"),
    (re.compile(r"\b(3200g|2200g|3500u|2500u)\b", re.I), "Radeon Vega 8"),
    (re.compile(r"\b(3700u|2700u)\b", re.I), "Radeon RX Vega 10"),
]

MOBO_BRAND_ALIASES = {
    "asustek": "asus",
    "asus": "asus",
    "micro": "msi",
    "msi": "msi",
    "gigabyte": "gigabyte",
    "asrock": "asrock",
    "biostar": "biostar",
    "evga": "evga",
    "nzxt": "nzxt",
    "colorful": "colorful",
    "maxsun": "maxsun",
    "ecs": "ecs",
    "supermicro": "supermicro",
}

MOBO_STOPWORDS = {
    "asustek", "asus", "computer", "inc", "corp", "corporation", "co", "ltd",
    "limited", "technology", "technologies", "micro", "star", "international",
    "msi", "gigabyte", "asrock", "biostar", "lenovo", "dell", "hp", "acer",
    "samsung", "apple", "electronics", "electronic", "group", "holding",
    "holdings", "industrial", "system", "systems", "motherboard", "mainboard",
    "baseboard", "desktop", "board", "rev", "ver", "version", "series",
    "to", "be", "filled", "by", "oem", "default", "string", "not", "applicable",
    "specified", "unknown", "none", "product", "name",
}

CHIPSET_RE = re.compile(
    r"\b([abxhzq]\d{3}[a-z0-9]{0,2}|x99|x79|x299|trx\d0|wrx\d0)\b",
    flags=re.IGNORECASE,
)


def normalize(text: str) -> str:
    s = text.lower()
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def infer_mobo_ram_type(name: str | None, socket: str | None) -> str | None:
    low = (name or "").lower()
    sock = (socket or "").upper().replace(" ", "")
    if "ddr5" in low or sock in ("AM5", "LGA1851"):
        return "DDR5"
    if "ddr4" in low or re.search(r"\bd4\b", low) or sock in ("AM4", "LGA1200", "LGA1151"):
        return "DDR4"
    if "ddr3" in low or re.search(r"\bd3\b", low) or sock in ("AM3+", "AM3", "FM2+", "FM2", "LGA1150", "LGA1155"):
        return "DDR3"
    return None


def _infer_amd_igpu_from_cpu(raw_gpu: str, cpu_name: str) -> str:
    low_gpu = normalize(raw_gpu)
    if low_gpu in ("amd radeon graphics", "radeon graphics", "amd radeon tm graphics"):
        for pat, igpu_name in AMD_IGPU_BY_CPU:
            if pat.search(cpu_name or ""):
                return igpu_name
    return raw_gpu


def _match_gpu_by_name(cur, raw_name: str, is_laptop: bool | None = None):
    cleaned = re.sub(
        r"\b(nvidia|amd|intel|geforce|radeon|graphics|family|corporation|series)\b",
        " ",
        raw_name,
        flags=re.IGNORECASE,
    )
    tokens = [t for t in normalize(cleaned).split() if len(t) >= 2]
    if not tokens:
        return None

    input_set = set(tokens)
    input_variants = input_set & GPU_VARIANT_TOKENS
    wants_laptop = bool(is_laptop) or any(t in input_set for t in ("laptop", "mobile"))

    candidates = []
    for size in range(min(len(tokens), 4), 0, -1):
        pattern = "%" + "%".join(tokens[:size]) + "%"
        cur.execute(
            """
            SELECT id, chipset AS label, normalized_name, vram_gb, benchmark_score, is_laptop, is_integrated
            FROM gpus
            WHERE normalized_name LIKE %s
            ORDER BY LENGTH(normalized_name) ASC, id ASC
            LIMIT 40
            """,
            (pattern,),
        )
        candidates = cur.fetchall()
        if candidates:
            break

    if not candidates:
        return None

    best_row = None
    best_key = None

    for row in candidates:
        cand_tokens = set(normalize(row["label"] or row["normalized_name"] or "").split())
        cand_variants = cand_tokens & GPU_VARIANT_TOKENS

        score = 0
        # Match exato de cada token do modelo (evita 7600 casar com 7600m)
        for t in tokens:
            if t in cand_tokens:
                score += 35
            elif any(t in ct for ct in cand_tokens):
                score += 5

        # Penalidade pesada se a GPU do banco tiver sufixo (XT, Ti, SUPER, etc.) que o PC não tem
        extra_variants = cand_variants - input_variants
        missing_variants = input_variants - cand_variants
        score -= len(extra_variants) * 100
        score -= len(missing_variants) * 80
        score += len(cand_variants & input_variants) * 50

        # Prioriza notebook vs. desktop corretamente
        if is_laptop is not None or wants_laptop:
            if bool(row["is_laptop"]) == wants_laptop:
                score += 40
            else:
                score -= 40

        # Prefere o nome mais próximo sem palavras sobrando
        noise = {"nvidia", "amd", "intel", "geforce", "radeon", "graphics"}
        extra_tokens = len((cand_tokens - noise) - input_set)
        score -= extra_tokens * 6

        sort_key = (score, -extra_tokens, row["benchmark_score"] or 0, -row["id"])
        if best_key is None or sort_key > best_key:
            best_key = sort_key
            best_row = row

    return best_row


def _match_cpu_by_name(cur, raw_name: str):
    cleaned = re.sub(r"\b\d+(st|nd|rd|th)\s+gen\b", " ", raw_name, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\b(cpu|processor|with|radeon|graphics|intel|amd|core)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    tokens = [t for t in normalize(cleaned).split() if len(t) >= 2]
    if not tokens:
        return None

    input_set = set(tokens)
    candidates = []
    for size in range(min(len(tokens), 4), 0, -1):
        pattern = "%" + "%".join(tokens[:size]) + "%"
        cur.execute(
            """
            SELECT id, name AS label, normalized_name, core_count, boost_clock_ghz, benchmark_score, is_laptop
            FROM cpus
            WHERE normalized_name LIKE %s
            ORDER BY LENGTH(normalized_name) ASC, id ASC
            LIMIT 40
            """,
            (pattern,),
        )
        candidates = cur.fetchall()
        if candidates:
            break

    if not candidates:
        return None

    best_row = None
    best_key = None

    for row in candidates:
        cand_tokens = set(normalize(row["label"] or row["normalized_name"] or "").split())
        score = 0
        for t in tokens:
            if t in cand_tokens:
                score += 40
            elif any(t in ct for ct in cand_tokens):
                score += 5

        noise = {"intel", "amd", "core", "processor", "cpu"}
        extra_tokens = len((cand_tokens - noise) - input_set)
        score -= extra_tokens * 10

        sort_key = (score, -extra_tokens, row["benchmark_score"] or 0, -row["id"])
        if best_key is None or sort_key > best_key:
            best_key = sort_key
            best_row = row

    return best_row


def _match_motherboard_by_name(cur, raw_name: str, ram_type: str | None = None):
    if not raw_name:
        return None

    low_raw = raw_name.lower()
    if any(
        junk in low_raw
        for junk in ("to be filled", "default string", "not specified", "not applicable", "system product")
    ):
        return None

    norm_raw = normalize(raw_name)
    tokens = [t for t in norm_raw.split() if len(t) >= 2]
    if not tokens:
        return None

    detected_brand = None
    for t in tokens:
        if t in MOBO_BRAND_ALIASES:
            detected_brand = MOBO_BRAND_ALIASES[t]
            break

    chipset_match = CHIPSET_RE.search(norm_raw)
    chipset_token = chipset_match.group(1).lower() if chipset_match else None
    chipset_base = (
        chipset_token[:-1]
        if (chipset_token and chipset_token.endswith("m") and len(chipset_token) == 5)
        else chipset_token
    )

    model_tokens = [t for t in tokens if t not in MOBO_STOPWORDS and not re.fullmatch(r"v\d+", t)]

    if not chipset_token and len(model_tokens) < 2:
        return None

    candidates = []
    if chipset_token:
        cur.execute(
            """
            SELECT id, name, socket, form_factor, max_memory_gb, memory_slots
            FROM motherboards
            WHERE name ILIKE %s
            LIMIT 80
            """,
            (f"%{chipset_token}%",),
        )
        candidates = cur.fetchall()

        if not candidates and chipset_base and chipset_base != chipset_token:
            cur.execute(
                """
                SELECT id, name, socket, form_factor, max_memory_gb, memory_slots
                FROM motherboards
                WHERE name ILIKE %s
                LIMIT 80
                """,
                (f"%{chipset_base}%",),
            )
            candidates = cur.fetchall()
    else:
        cur.execute(
            """
            SELECT id, name, socket, form_factor, max_memory_gb, memory_slots
            FROM motherboards
            WHERE name ILIKE %s AND name ILIKE %s
            LIMIT 50
            """,
            (f"%{model_tokens[0]}%", f"%{model_tokens[1]}%"),
        )
        candidates = cur.fetchall()

    if not candidates:
        return None

    best_row = None
    best_score = -1

    for row in candidates:
        cand_norm = normalize(row["name"])
        cand_tokens = set(cand_norm.split())

        cand_ram = infer_mobo_ram_type(row["name"], row["socket"])
        if ram_type and cand_ram and ram_type.upper() != cand_ram.upper():
            continue

        score = 0

        if detected_brand:
            if detected_brand in cand_tokens:
                score += 40
            else:
                score -= 15

        if chipset_token:
            if chipset_token in cand_tokens:
                score += 50
            elif chipset_base and any(t.startswith(chipset_base) for t in cand_tokens):
                score += 30
            else:
                continue

        matched_model = 0
        for mt in model_tokens:
            if mt == chipset_token:
                continue
            if mt in cand_tokens:
                score += 18
                matched_model += 1
            elif len(mt) >= 4 and any(mt in ct or ct in mt for ct in cand_tokens if len(ct) >= 4):
                score += 8
                matched_model += 1

        extra_tokens = len(cand_tokens - set(model_tokens) - ({detected_brand} if detected_brand else set()))
        score -= extra_tokens * 2

        if not chipset_token and matched_model < 2:
            continue

        if score > best_score:
            best_score = score
            best_row = row

    min_score = 45 if chipset_token else 35
    return best_row if (best_row and best_score >= min_score) else None


@app.get("/")
def serve_home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/games")
def serve_games():
    return FileResponse(STATIC_DIR / "games.html")


@app.get("/report")
def serve_report():
    return FileResponse(STATIC_DIR / "report.html")


@app.get("/about", response_class=HTMLResponse)
def about_page():
    return FileResponse(STATIC_DIR / "about.html")


@app.get("/forum")
def serve_forum():
    return FileResponse(STATIC_DIR / "forum.html")


@app.get("/forum/new")
def serve_forum_new():
    return FileResponse(STATIC_DIR / "forum_new.html")


@app.get("/forum/post")
def serve_forum_post():
    return FileResponse(STATIC_DIR / "forum_post.html")


@app.get("/profile")
def serve_profile():
    return FileResponse(STATIC_DIR / "profile.html")


@app.get("/api/games")
def list_games():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT g.id, g.slug, g.title, g.steam_appid, g.min_gpu_score,
                   g.rec_gpu_score, g.min_ram_gb, g.requires_ssd,
                   EXISTS(SELECT 1 FROM game_profiles gp WHERE gp.game_id = g.id) AS has_verified_profile
            FROM games g
            ORDER BY g.title
            """
        )
        return cur.fetchall()


@app.get("/api/games/search")
def search_games_hybrid(q: str = Query(..., min_length=2)):
    """Busca primeiro no Postgres local e complementa ao vivo com a Steam Store."""
    like = f"%{q.strip()}%"
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT slug, title, steam_appid,
                   EXISTS(SELECT 1 FROM game_profiles gp WHERE gp.game_id = games.id) AS verified
            FROM games
            WHERE title ILIKE %s
            ORDER BY title ASC
            LIMIT 8
            """,
            (like,),
        )
        local_rows = cur.fetchall()

    results = []
    seen_appids = set()
    for r in local_rows:
        if r["steam_appid"]:
            seen_appids.add(r["steam_appid"])
        results.append({
            "slug": r["slug"],
            "title": r["title"],
            "steam_appid": r["steam_appid"],
            "cover_url": (
                f"https://cdn.cloudflare.steamstatic.com/steam/apps/{r['steam_appid']}/header.jpg"
                if r["steam_appid"] else None
            ),
            "in_db": True,
            "verified": r["verified"],
        })

    try:
        steam_items = search_steam_store(q, limit=8)
        for item in steam_items:
            if item["steam_appid"] not in seen_appids:
                results.append(item)
    except Exception:
        pass

    return results[:12]


@app.post("/api/games/import/steam/{appid}")
def import_from_steam(appid: int):
    with get_conn() as conn:
        with conn.cursor() as cur:
            game = import_steam_game(cur, appid)
        conn.commit()
    return {
        "slug": game["slug"],
        "title": game["title"],
        "steam_appid": game["steam_appid"],
        "min_gpu_score": game["min_gpu_score"],
        "rec_gpu_score": game["rec_gpu_score"],
        "min_ram_gb": game["min_ram_gb"],
        "requires_ssd": game["requires_ssd"],
    }


@app.post("/api/catalog/evaluate")
def evaluate_catalog(rig: RigConfig):
    """Calcula FPS estimado para todos os jogos do catálogo com base no PC atual."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM gpus WHERE id = %s", (rig.gpu_id,))
        gpu = cur.fetchone()
        if not gpu:
            return []
        cpu = None
        if rig.cpu_id:
            cur.execute("SELECT * FROM cpus WHERE id = %s", (rig.cpu_id,))
            cpu = cur.fetchone()
        mobo = None
        if rig.motherboard_id:
            cur.execute("SELECT * FROM motherboards WHERE id = %s", (rig.motherboard_id,))
            mobo = cur.fetchone()

        cur.execute("SELECT * FROM games ORDER BY title")
        games = cur.fetchall()
        results = []
        for g in games:
            ev = evaluate_game_for_rig(cur, g, gpu, cpu, rig, motherboard=mobo)
            results.append({
                "slug": g["slug"],
                "title": g["title"],
                "steam_appid": g["steam_appid"],
                "estimated_fps": ev["estimated_fps"],
                "resolution": ev["resolution"],
                "verdict": ev["verdict"],
                "verdict_level": ev["verdict_level"],
                "graphics_api": ev["graphics_api"],
                "requires_ssd": g["requires_ssd"],
                "min_gpu_score": g["min_gpu_score"],
            })
        return results


@app.get("/api/hardware/search")
def search_hardware(
    type: str = Query(..., pattern="^(gpu|cpu|motherboard)$"),
    q: str = Query("", min_length=1),
):
    tokens = [t for t in normalize(q).split() if t]
    if not tokens:
        return []

    with get_conn() as conn, conn.cursor() as cur:
        if type == "gpu":
            where_clauses = " AND ".join(["normalized_name LIKE %s"] * len(tokens))
            params = [f"%{t}%" for t in tokens]
            cur.execute(
                f"""
                SELECT id, chipset AS label, manufacturer, vram_gb, benchmark_score,
                       is_laptop, is_integrated
                FROM gpus
                WHERE {where_clauses}
                ORDER BY benchmark_score DESC NULLS LAST, chipset ASC
                LIMIT 20
                """,
                params,
            )
            return cur.fetchall()

        if type == "cpu":
            where_clauses = " AND ".join(["normalized_name LIKE %s"] * len(tokens))
            params = [f"%{t}%" for t in tokens]
            cur.execute(
                f"""
                SELECT id, name AS label, core_count, boost_clock_ghz,
                       benchmark_score, is_laptop
                FROM cpus
                WHERE {where_clauses}
                ORDER BY benchmark_score DESC NULLS LAST, name ASC
                LIMIT 20
                """,
                params,
            )
            return cur.fetchall()

        where_clauses = " AND ".join(["(name ILIKE %s OR COALESCE(socket, '') ILIKE %s)"] * len(tokens))
        params = []
        for t in tokens:
            params.extend([f"%{t}%", f"%{t}%"])

        cur.execute(
            f"""
            SELECT id, name, socket, form_factor, max_memory_gb, memory_slots
            FROM motherboards
            WHERE {where_clauses}
            ORDER BY name ASC
            LIMIT 20
            """,
            params,
        )
        rows = cur.fetchall()
        return [
            {
                "id": r["id"],
                "label": r["name"],
                "socket": r["socket"],
                "form_factor": r["form_factor"],
                "memory_slots": r["memory_slots"],
                "max_memory_gb": r["max_memory_gb"],
                "ram_type": infer_mobo_ram_type(r["name"], r["socket"]),
            }
            for r in rows
        ]


@app.post("/api/scanner/resolve")
def resolve_scanner_payload(payload: ScannerResolveRequest):
    """Recebe telemetria bruta do Scanner Local e resolve os IDs nas tabelas do Postgres."""
    with get_conn() as conn, conn.cursor() as cur:
        cpu = _match_cpu_by_name(cur, payload.cpu_name) if payload.cpu_name else None
        inferred_laptop = bool(payload.is_laptop or (cpu and cpu["is_laptop"]))

        best_gpu = None
        for raw_gpu in payload.gpu_candidates:
            resolved_gpu_name = _infer_amd_igpu_from_cpu(raw_gpu, payload.cpu_name)
            candidate = _match_gpu_by_name(cur, resolved_gpu_name, is_laptop=inferred_laptop)
            if candidate:
                if best_gpu is None or (candidate["benchmark_score"] or 0) > (best_gpu["benchmark_score"] or 0):
                    best_gpu = candidate

        is_laptop = bool(inferred_laptop or (best_gpu and best_gpu["is_laptop"]))

        mobo = None
        if not is_laptop and payload.motherboard_name:
            mobo = _match_motherboard_by_name(cur, payload.motherboard_name, ram_type=payload.ram_type)

    ram_type = payload.ram_type
    if mobo and not payload.ram_type:
        inferred = infer_mobo_ram_type(mobo["name"], mobo["socket"])
        if inferred:
            ram_type = inferred

    return {
        "gpu_id": best_gpu["id"] if best_gpu else None,
        "gpu_label": best_gpu["label"] if best_gpu else "",
        "cpu_id": cpu["id"] if cpu else None,
        "cpu_label": cpu["label"] if cpu else "",
        "motherboard_id": mobo["id"] if mobo else None,
        "motherboard_label": mobo["name"] if mobo else "",
        "motherboard_socket": mobo["socket"] if mobo else None,
        "motherboard_slots": mobo["memory_slots"] if mobo else None,
        "ram_type": ram_type,
        "ram_sticks": payload.ram_sticks,
        "ram_stick_gb": payload.ram_stick_gb,
        "is_dual_channel": payload.is_dual_channel,
        "has_ssd": payload.has_ssd,
        "is_laptop": is_laptop,
        "raw_detected": {
            "gpu_candidates": payload.gpu_candidates,
            "cpu_name": payload.cpu_name,
            "motherboard_name": payload.motherboard_name,
        },
    }


@app.post("/api/hardware/detect-gpu")
def detect_gpu(payload: DetectGpuRequest):
    raw = payload.renderer
    cleaned = raw
    m = re.search(r"ANGLE\s*\([^,]+,\s*([^,(]+)", raw, re.IGNORECASE)
    if m:
        cleaned = m.group(1)
    cleaned = re.sub(
        r"\b(direct3d\d*|opengl|vulkan|d3d\d*|vs_\d+_\d+|ps_\d+_\d+|family|graphics)\b",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\(r\)|\(tm\)", "", cleaned, flags=re.IGNORECASE)
    tokens = [t for t in normalize(cleaned).split() if len(t) >= 2]
    if not tokens:
        return {"matched": False, "raw": raw, "gpu": None}

    with get_conn() as conn, conn.cursor() as cur:
        for size in range(min(len(tokens), 4), 1, -1):
            pattern = "%" + "%".join(tokens[:size]) + "%"
            cur.execute(
                """
                SELECT id, chipset AS label, vram_gb, benchmark_score, is_laptop, is_integrated
                FROM gpus
                WHERE normalized_name LIKE %s
                ORDER BY benchmark_score DESC NULLS LAST
                LIMIT 1
                """,
                (pattern,),
            )
            row = cur.fetchone()
            if row:
                return {"matched": True, "raw": raw, "gpu": row}

    return {"matched": False, "raw": raw, "gpu": None}


@app.post("/api/evaluate")
def evaluate_setup(req: EvaluateRequest):
    with get_conn() as conn, conn.cursor() as cur:
        return run_single_evaluation(cur, req)


@app.post("/api/analyze-log")
def api_analyze_log(req: AnalyzeLogRequest):
    with get_conn() as conn:
        with conn.cursor() as cur:
            return analyze_telemetry_log(cur, req)
