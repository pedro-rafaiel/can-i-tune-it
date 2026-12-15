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


def _match_gpu_by_name(cur, raw_name: str):
    cleaned = re.sub(
        r"\b(nvidia|amd|intel|geforce|radeon|graphics|family|corporation)\b",
        " ",
        raw_name,
        flags=re.IGNORECASE,
    )
    tokens = [t for t in normalize(cleaned).split() if len(t) >= 2]
    if not tokens:
        return None

    for size in range(min(len(tokens), 4), 0, -1):
        pattern = "%" + "%".join(tokens[:size]) + "%"
        cur.execute(
            """
            SELECT id, chipset AS label, vram_gb, benchmark_score, is_laptop, is_integrated
            FROM gpus
            WHERE normalized_name LIKE %s
            ORDER BY benchmark_score DESC NULLS LAST, id ASC
            LIMIT 1
            """,
            (pattern,),
        )
        row = cur.fetchone()
        if row:
            return row
    return None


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

    for size in range(min(len(tokens), 4), 0, -1):
        pattern = "%" + "%".join(tokens[:size]) + "%"
        cur.execute(
            """
            SELECT id, name AS label, core_count, boost_clock_ghz, benchmark_score, is_laptop
            FROM cpus
            WHERE normalized_name LIKE %s
            ORDER BY benchmark_score DESC NULLS LAST, id ASC
            LIMIT 1
            """,
            (pattern,),
        )
        row = cur.fetchone()
        if row:
            return row
    return None


def _match_motherboard_by_name(cur, raw_name: str):
    tokens = [t for t in normalize(raw_name).split() if len(t) >= 2]
    if not tokens:
        return None

    model_tokens = [
        t for t in tokens
        if t not in ("asustek", "computer", "inc", "msi", "gigabyte", "asrock", "biostar", "lenovo", "dell", "hp")
    ]
    search_tokens = model_tokens if model_tokens else tokens

    for size in range(min(len(search_tokens), 3), 0, -1):
        where_clauses = " AND ".join(["name ILIKE %s"] * size)
        params = [f"%{t}%" for t in search_tokens[:size]]
        cur.execute(
            f"""
            SELECT id, name, socket, form_factor, max_memory_gb, memory_slots
            FROM motherboards
            WHERE {where_clauses}
            ORDER BY LENGTH(name) ASC
            LIMIT 1
            """,
            params,
        )
        row = cur.fetchone()
        if row:
            return row
    return None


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
        best_gpu = None
        for raw_gpu in payload.gpu_candidates:
            candidate = _match_gpu_by_name(cur, raw_gpu)
            if candidate:
                if best_gpu is None or (candidate["benchmark_score"] or 0) > (best_gpu["benchmark_score"] or 0):
                    best_gpu = candidate

        cpu = _match_cpu_by_name(cur, payload.cpu_name) if payload.cpu_name else None
        mobo = _match_motherboard_by_name(cur, payload.motherboard_name) if payload.motherboard_name else None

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
        "is_laptop": bool(payload.is_laptop or (best_gpu and best_gpu["is_laptop"])),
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
