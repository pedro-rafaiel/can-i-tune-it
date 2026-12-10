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
    m = re.search(r"(\d+)\s*GB", mem_line, flags=re.IGNORECASE)
    if m:
        val = int(m.group(1))
        return max(4, min(64, val))
    return default


def _lookup_gpu_score(cur, graphics_line: str, default_score: int) -> int:
    if not graphics_line:
        return default_score

    # Extrai candidatos de modelos (RTX 3060, GTX 1060, RX 580, Arc A750, Vega 8, Iris Xe, etc.)
    patterns = [
        r"\b(rtx\s*\d{4}(?:\s*ti|\s*super)?)\b",
        r"\b(gtx\s*\d{3,4}(?:\s*ti|\s*super)?)\b",
        r"\b(gt\s*\d{3,4})\b",
        r"\b(rx\s*\d{3,4}(?:\s*xt|\s*xtx|\s*gre)?)\b",
        r"\b(r[79]\s*\d{3}x?)\b",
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
                ORDER BY benchmark_score ASC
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


def _lookup_cpu_score(cur, processor_line: str, default_score: int = 28) -> int:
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
                ORDER BY benchmark_score ASC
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


def import_steam_game(cur, appid: int) -> dict:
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
    title = game_data.get("name", f"Steam App {appid}").strip()
    pc_req = game_data.get("pc_requirements") or {}
    if isinstance(pc_req, list):
        pc_req = {}

    min_text = _strip_html(pc_req.get("minimum", ""))
    rec_text = _strip_html(pc_req.get("recommended", ""))

    min_ram = _extract_ram_gb(min_text, default=8)
    requires_ssd = bool(re.search(r"\bssd\b|solid\s+state", min_text + "\n" + rec_text, flags=re.IGNORECASE))

    min_gpu_line = _extract_field(min_text, ["Graphics", "Video Card", "GPU"])
    rec_gpu_line = _extract_field(rec_text, ["Graphics", "Video Card", "GPU"])
    min_cpu_line = _extract_field(min_text, ["Processor", "CPU"])

    min_gpu_score = _lookup_gpu_score(cur, min_gpu_line, default_score=14)
    rec_gpu_score = _lookup_gpu_score(cur, rec_gpu_line, default_score=max(min_gpu_score + 20, 42))
    if rec_gpu_score < min_gpu_score:
        rec_gpu_score = min(95, min_gpu_score + 18)

    min_cpu_score = _lookup_cpu_score(cur, min_cpu_line, default_score=25)
    slug = slugify(title)

    cur.execute(
        """
        INSERT INTO games (slug, title, steam_appid, min_gpu_score, rec_gpu_score, min_cpu_score, min_ram_gb, requires_ssd)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (slug) DO UPDATE SET
            steam_appid = EXCLUDED.steam_appid,
            min_gpu_score = EXCLUDED.min_gpu_score,
            rec_gpu_score = EXCLUDED.rec_gpu_score,
            min_cpu_score = EXCLUDED.min_cpu_score,
            min_ram_gb = EXCLUDED.min_ram_gb,
            requires_ssd = EXCLUDED.requires_ssd
        RETURNING *
        """,
        (slug, title[:200], appid, min_gpu_score, rec_gpu_score, min_cpu_score, min_ram, requires_ssd),
    )
    return cur.fetchone()
