import html
import json
import re
import urllib.parse
import urllib.request
from fastapi import HTTPException

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CanITuneIt/1.0"}


def _http_get_json(url: str, timeout: int = 8) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Falha ao consultar a Steam: {exc}")


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s[:110] or "steam-game"


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<br\s*/?>|</li>|</p>", "\n", raw, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    return html.unescape(text)


def _extract_field(text: str, field_names: list[str]) -> str:
    for line in text.splitlines():
        clean = line.strip()
        for name in field_names:
            m = re.match(rf"^{name}\s*:\s*(.+)$", clean, flags=re.IGNORECASE)
            if m:
                return m.group(1).strip()
    return ""


def _extract_ram_gb(text: str, default: int = 8) -> int:
    mem_line = _extract_field(text, ["Memory", "RAM", "Memória"]) or text
    m_gb = re.search(r"(\d+)\s*GB", mem_line, flags=re.IGNORECASE)
    if m_gb:
        return max(2, min(64, int(m_gb.group(1))))
    m_mb = re.search(r"(\d+)\s*MB", mem_line, flags=re.IGNORECASE)
    if m_mb:
        return max(1, round(int(m_mb.group(1)) / 1024))
    return default


def _extract_storage_gb(text: str) -> float | None:
    line = _extract_field(text, ["Storage", "Hard Drive", "Disk Space", "Armazenamento"]) or ""
    m_gb = re.search(r"(\d+(?:[.,]\d+)?)\s*GB", line, flags=re.IGNORECASE)
    if m_gb:
        return float(m_gb.group(1).replace(",", "."))
    m_mb = re.search(r"(\d+(?:[.,]\d+)?)\s*MB", line, flags=re.IGNORECASE)
    if m_mb:
        return float(m_mb.group(1).replace(",", ".")) / 1024.0
    return None


def _estimate_fallback_gpu_score(
    graphics_line: str,
    storage_gb: float | None,
    min_ram_gb: int,
    is_light_genre: bool,
) -> int:
    """Estima um score realista quando a Steam não cita um modelo específico de GPU."""
    low = (graphics_line or "").lower()

    m_mb = re.search(r"(\d+)\s*mb", low)
    if m_mb:
        mb = int(m_mb.group(1))
        if mb <= 512:
            return 2
        return 4

    m_gb = re.search(r"(\d+)\s*gb", low)
    if m_gb:
        gb = int(m_gb.group(1))
        if gb <= 1:
            return 4
        if gb <= 2:
            return 8
        if gb <= 4:
            return 18
        if gb <= 6:
            return 30
        return 42

    if any(k in low for k in ("integrated", "onboard", "shader model", "opengl", "directx 9", "directx 10")):
        return 3

    if storage_gb is not None:
        if storage_gb <= 2.0:
            return 3
        if storage_gb <= 8.0 and min_ram_gb <= 8:
            return 6 if is_light_genre else 10
        if storage_gb >= 60.0:
            return 32
        if storage_gb >= 35.0:
            return 24

    if min_ram_gb <= 4:
        return 4
    return 10 if is_light_genre else 16


def _lookup_gpu_score(cur, graphics_line: str, fallback_score: int) -> tuple[int, bool]:
    """Retorna (score, matched_model) buscando o menor score entre os modelos citados."""
    if not graphics_line:
        return fallback_score, False

    patterns = [
        r"\b(rtx\s*\d{4}(?:\s*ti|\s*super)?)\b",
        r"\b(gtx\s*\d{3,4}(?:\s*ti|\s*super)?)\b",
        r"\b(gt\s*\d{3,4})\b",
        r"\b(rx\s*\d{3,4}(?:\s*xt|\s*xtx|\s*gre)?)\b",
        r"\b(r[579]\s*\d{3}x?)\b",
        r"\b(hd\s*graphics\s*\d{3,4})\b",
        r"\b(uhd\s*(?:graphics\s*)?\d{3})\b",
        r"\b(hd\s*\d{4})\b",
        r"\b(arc\s*[ab]\d{3})\b",
        r"\b(iris\s*xe)\b",
        r"\b(vega\s*\d+)\b",
    ]
    found_scores = []
    low = graphics_line.lower()

    for pat in patterns:
        for match in re.finditer(pat, low):
            token = re.sub(r"\s+", " ", match.group(1)).strip()
            parts = token.split()
            where = " AND ".join(["normalized_name LIKE %s"] * len(parts))
            params = [f"%{p}%" for p in parts]
            cur.execute(
                f"""
                SELECT benchmark_score FROM gpus
                WHERE {where} AND benchmark_score IS NOT NULL AND is_laptop = FALSE
                ORDER BY benchmark_score DESC
                LIMIT 1
                """,
                params,
            )
            row = cur.fetchone()
            if row and row["benchmark_score"]:
                found_scores.append(int(row["benchmark_score"]))

    if found_scores:
        return min(found_scores), True
    return fallback_score, False


def _lookup_cpu_score(cur, processor_line: str, default_score: int = 20) -> int:
    if not processor_line:
        return default_score

    patterns = [
        r"\b(ryzen\s*[3579]\s*\d{4}[a-z0-9]*)\b",
        r"\b(i[3579][\s-]*\d{4,5}[a-z]*)\b",
        r"\b(fx[\s-]*\d{4})\b",
    ]
    found_scores = []
    low = processor_line.lower()

    for pat in patterns:
        for match in re.finditer(pat, low):
            tokens = re.sub(r"[^a-z0-9]+", " ", match.group(1)).strip().split()
            where = " AND ".join(["normalized_name LIKE %s"] * len(tokens))
            params = [f"%{t}%" for t in tokens]
            cur.execute(
                f"""
                SELECT benchmark_score FROM cpus
                WHERE {where} AND benchmark_score IS NOT NULL
                ORDER BY benchmark_score DESC
                LIMIT 1
                """,
                params,
            )
            row = cur.fetchone()
            if row and row["benchmark_score"]:
                found_scores.append(int(row["benchmark_score"]))

    if found_scores:
        return min(found_scores)
    return default_score


def search_steam_store(term: str, limit: int = 10) -> list[dict]:
    encoded = urllib.parse.quote(term.strip())
    url = f"https://store.steampowered.com/api/storesearch/?term={encoded}&l=portuguese&cc=BR"
    data = _http_get_json(url)
    items = data.get("items", [])[:limit]
    return [
        {
            "steam_appid": item["id"],
            "title": item["name"],
            "cover_url": f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{item['id']}/header.jpg",
            "in_db": False,
        }
        for item in items
        if item.get("type") == "app"
    ]


def import_steam_game(cur, appid: int, _depth: int = 0) -> dict:
    # 1. Já existe no cache do Postgres?
    cur.execute("SELECT * FROM games WHERE steam_appid = %s LIMIT 1", (appid,))
    existing = cur.fetchone()
    if existing:
        return existing

    # 2. Busca detalhes em inglês na Steam (melhor padronização de requisitos)
    url = f"https://store.steampowered.com/api/appdetails?appids={appid}&l=english"
    payload = _http_get_json(url)
    entry = payload.get(str(appid), {})
    if not entry.get("success") or not entry.get("data"):
        raise HTTPException(status_code=404, detail="Jogo não encontrado na Steam.")

    game_data = entry["data"]
    app_type = (game_data.get("type") or "").lower()

    # Filtra DLCs, trilhas sonoras, demos e vídeos (redireciona DLC para o jogo base se houver)
    if app_type != "game":
        base_appid = (game_data.get("fullgame") or {}).get("appid")
        if base_appid and str(base_appid).isdigit() and _depth == 0:
            return import_steam_game(cur, int(base_appid), _depth=1)
        raise HTTPException(
            status_code=400,
            detail="Este item da Steam não é um jogo base (DLC, trilha sonora ou demo).",
        )

    title = game_data.get("name", f"Steam App {appid}").strip()
    pc_req = game_data.get("pc_requirements") or {}
    if isinstance(pc_req, list):
        pc_req = {}

    genres = {g.get("description", "").lower() for g in (game_data.get("genres") or [])}
    is_light_genre = bool(genres & {"indie", "casual"})

    min_text = _strip_html(pc_req.get("minimum", ""))
    rec_text = _strip_html(pc_req.get("recommended", ""))

    min_ram = _extract_ram_gb(min_text, default=4 if is_light_genre else 8)
    storage_gb = _extract_storage_gb(min_text) or _extract_storage_gb(rec_text)
    requires_ssd = bool(re.search(r"\bssd\b|solid\s+state", min_text + "\n" + rec_text, flags=re.IGNORECASE))

    min_gpu_line = _extract_field(min_text, ["Graphics", "Video Card", "GPU"])
    rec_gpu_line = _extract_field(rec_text, ["Graphics", "Video Card", "GPU"])
    min_cpu_line = _extract_field(min_text, ["Processor", "CPU"])

    min_fallback = _estimate_fallback_gpu_score(min_gpu_line, storage_gb, min_ram, is_light_genre)
    min_gpu_score, min_matched = _lookup_gpu_score(cur, min_gpu_line, fallback_score=min_fallback)

    proportional_rec = min(95, max(min_gpu_score + 6, round(min_gpu_score * 1.65)))
    rec_gpu_score, rec_matched = _lookup_gpu_score(cur, rec_gpu_line, fallback_score=proportional_rec)

    if rec_gpu_score < min_gpu_score:
        rec_gpu_score = proportional_rec

    # Piso realista para jogos AAA pesados em disco
    if storage_gb is not None:
        if storage_gb >= 70.0:
            min_gpu_score = max(min_gpu_score, 26)
            rec_gpu_score = max(rec_gpu_score, 44)
        elif storage_gb >= 40.0:
            min_gpu_score = max(min_gpu_score, 22)
            rec_gpu_score = max(rec_gpu_score, 34)

    # Proteção contra jogos muito leves (<= 4GB em disco e Indie/Casual) com requisito exagerado
    if is_light_genre and storage_gb is not None and storage_gb <= 4.0 and min_matched:
        min_gpu_score = min(min_gpu_score, 14)
        rec_gpu_score = min(rec_gpu_score, 26)

    default_cpu = 12 if min_gpu_score <= 6 else 22
    min_cpu_score = _lookup_cpu_score(cur, min_cpu_line, default_score=default_cpu)
    slug = slugify(title)

    cur.execute(
        """
        INSERT INTO games (slug, title, steam_appid, min_gpu_score, rec_gpu_score, min_cpu_score, min_ram_gb, requires_ssd)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (slug) DO UPDATE SET
            steam_appid = COALESCE(games.steam_appid, EXCLUDED.steam_appid)
        RETURNING *
        """,
        (slug, title[:200], appid, min_gpu_score, rec_gpu_score, min_cpu_score, min_ram, requires_ssd),
    )
    return cur.fetchone()
