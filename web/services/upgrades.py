import os
import re
from urllib.parse import quote_plus

AMAZON_TAG = os.getenv("AMAZON_AFFILIATE_TAG", "")
ML_TAG = os.getenv("ML_AFFILIATE_TAG", "")
SHOPEE_TAG = os.getenv("SHOPEE_AFFILIATE_TAG", "")


def _norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _is_same_hardware(current_name: str | None, offer_name: str | None) -> bool:
    """Evita recomendar a mesma peça que o usuário já tem no rig."""
    cur_norm = _norm(current_name)
    off_norm = _norm(offer_name)
    if not cur_norm or not off_norm:
        return False
    if cur_norm in off_norm:
        return True
    # Compara tokens de modelo (ex: '5600', '580', '12400f', '4060')
    cur_models = {t for t in cur_norm.split() if any(c.isdigit() for c in t) and len(t) >= 3}
    off_models = {t for t in off_norm.split() if any(c.isdigit() for c in t) and len(t) >= 3}
    return bool(cur_models and cur_models.issubset(off_models))


def infer_cpu_socket(cpu_name: str | None) -> str | None:
    """Infere o socket pela família da CPU quando a placa-mãe não foi informada."""
    if not cpu_name:
        return None
    low = cpu_name.lower()

    if "ryzen" in low:
        m = re.search(r"\b([1-9])\d{3}", low)
        if m:
            gen = int(m.group(1))
            return "AM5" if gen >= 7 else "AM4"
    if "intel" in low or re.search(r"\bi[3579][-\s]?\d{4,5}", low):
        m = re.search(r"\b(1[234])\d{2,3}", low)
        if m:
            return "LGA1700"
        m_old = re.search(r"\b(1[01])\d{2,3}", low)
        if m_old:
            return "LGA1200"
    return None


def build_store_links(query: str) -> list[dict]:
    """Gera links de busca já filtrados por confiabilidade nas 3 lojas."""
    q = quote_plus(query)

    amz_url = f"https://www.amazon.com.br/s?k={q}&rh=p_72%3A17833786011"
    if AMAZON_TAG:
        amz_url += f"&tag={quote_plus(AMAZON_TAG)}"

    ml_slug = query.strip().replace(" ", "-")
    ml_url = f"https://lista.mercadolivre.com.br/{quote_plus(ml_slug)}_ItemTypeID_N_NoIndex_True"
    if ML_TAG:
        ml_url += f"?matt_tool={quote_plus(ML_TAG)}"

    shopee_url = f"https://shopee.com.br/search?keyword={q}&ratingFilter=4"
    if SHOPEE_TAG:
        shopee_url += f"&af_id={quote_plus(SHOPEE_TAG)}"

    return [
        {"store": "Amazon", "badge": "4★+ / Prime", "url": amz_url},
        {"store": "M. Livre", "badge": "Novo / Lojas Oficiais", "url": ml_url},
        {"store": "Shopee", "badge": "4★+ / Mall", "url": shopee_url},
    ]


def recommend_upgrades(cur, rig, game: dict, gpu: dict, cpu: dict | None, motherboard: dict | None) -> list[dict]:
    """Seleciona upgrades realmente compatíveis com o setup e prioriza o maior gargalo."""
    suggestions: list[dict] = []
    gpu_score = gpu.get("benchmark_score") or 0
    rec_gpu = game.get("rec_gpu_score") or 50
    min_ram = game.get("min_ram_gb") or 16
    min_cpu = game.get("min_cpu_score") or 40
    total_ram = rig.total_ram_gb

    socket = (motherboard.get("socket") if motherboard else None) or infer_cpu_socket(cpu["name"] if cpu else None)

    def fetch_best_curated(
        category: str,
        ram_type: str | None = None,
        min_score: int | None = None,
        sock: str | None = None,
        exclude_name: str | None = None,
    ):
        clauses = ["active = TRUE", "category = %s", "is_laptop = %s"]
        params: list = [category, bool(rig.is_laptop)]
        if ram_type:
            clauses.append("ram_type = %s")
            params.append(ram_type)
        if min_score is not None:
            clauses.append("target_score >= %s")
            params.append(min_score)
        if sock:
            clauses.append("socket = %s")
            params.append(sock)

        cur.execute(
            f"""
            SELECT product_name, brand, category, tier, store, seller_badge,
                   price_brl, affiliate_url, search_query
            FROM upgrade_offers
            WHERE {' AND '.join(clauses)}
            ORDER BY price_brl ASC NULLS LAST
            LIMIT 5
            """,
            params,
        )
        rows = cur.fetchall()
        if exclude_name:
            rows = [r for r in rows if not _is_same_hardware(exclude_name, r["product_name"])]
        return rows[:2]

    # 1. Gargalo de SSD
    if game.get("requires_ssd") and not rig.has_ssd:
        rows = fetch_best_curated("ssd")
        if rows:
            suggestions.append(_format_offer(rows[0], "Elimina travamentos de mapa e reduz loading em até 4x"))
        else:
            q = "SSD NVMe M.2 1TB Kingston NV3"
            suggestions.append(_fallback_offer("ssd", "mid", q, "Elimina travamentos de mapa e reduz loading em até 4x"))

    # 2. Gargalo de RAM (capacidade ou Single Channel)
    if not rig.is_dual_channel or total_ram < min_ram:
        form = "SO-DIMM Notebook" if rig.is_laptop else "Desktop"
        reason = (
            f"Ativar Dual Channel ({rig.ram_type}) libera mais estabilidade nos 1% lows e evita engasgos"
            if not rig.is_dual_channel
            else f"Subir para pelo menos {min_ram}GB evita quedas bruscas de FPS por falta de memória"
        )
        rows = fetch_best_curated("ram", ram_type=rig.ram_type)
        if rows:
            suggestions.append(_format_offer(rows[0], reason))
        else:
            q = f"Memoria RAM {rig.ram_stick_gb}GB {rig.ram_type} 3200MHz {form} Kingston"
            suggestions.append(_fallback_offer("ram", "entry", q, reason))

    # 3. Gargalo de GPU (apenas desktop)
    if not rig.is_laptop and gpu_score < rec_gpu:
        rows = fetch_best_curated(
            "gpu",
            min_score=max(rec_gpu, gpu_score + 15),
            exclude_name=gpu.get("chipset"),
        )
        if rows:
            for r in rows[:2]:
                suggestions.append(_format_offer(r, f"Sobe o desempenho gráfico acima do recomendado para {game['title']}"))
        else:
            q = "Placa de Video RX 7600 8GB" if rec_gpu <= 62 else "Placa de Video RTX 4060 8GB"
            suggestions.append(_fallback_offer("gpu", "mid", q, f"Sobe o desempenho gráfico acima do recomendado para {game['title']}"))

    # 4. Gargalo de CPU (somente desktop, socket conhecido e quando há gargalo real)
    cpu_score = (cpu.get("benchmark_score") or 50) if cpu else 50
    if not rig.is_laptop and cpu and socket and cpu_score < min_cpu:
        rows = fetch_best_curated(
            "cpu",
            min_score=max(65, cpu_score + 15),
            sock=socket,
            exclude_name=cpu.get("name"),
        )
        if rows:
            suggestions.append(_format_offer(rows[0], f"Upgrade direto no mesmo socket ({socket}) sem trocar a placa-mãe"))

    return suggestions[:4]


def _format_offer(row: dict, reason: str) -> dict:
    return {
        "product_name": row["product_name"],
        "brand": row["brand"],
        "category": row["category"],
        "tier": row["tier"],
        "reason": reason,
        "best_store": row["store"],
        "seller_badge": row["seller_badge"],
        "price_brl": float(row["price_brl"]) if row["price_brl"] is not None else None,
        "affiliate_url": row["affiliate_url"],
        "store_links": build_store_links(row["search_query"]),
    }


def _fallback_offer(category: str, tier: str, query: str, reason: str) -> dict:
    links = build_store_links(query)
    return {
        "product_name": query,
        "brand": "Curadoria",
        "category": category,
        "tier": tier,
        "reason": reason,
        "best_store": "Amazon",
        "seller_badge": "4★+ / Prime",
        "price_brl": None,
        "affiliate_url": links[0]["url"],
        "store_links": links,
    }
