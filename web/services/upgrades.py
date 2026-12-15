import re

GPU_MODEL_RE = re.compile(
    r"\b((?:rtx|gtx|rx)\s*\d{4}\s*(?:ti|super|xt|xtx|gre)?|arc\s*[ab]\d{3})\b",
    re.IGNORECASE,
)
CPU_MODEL_RE = re.compile(
    r"\b(ryzen\s*\d\s*\d{4}[a-z0-9]*|i[3579][-\s]?\d{4,5}[a-z]*)\b",
    re.IGNORECASE,
)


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


def _resolve_hardware_id(
    cur,
    category: str,
    text: str | None,
    target_score: int | None = None,
) -> int | None:
    """Encontra o ID mais próximo nas tabelas gpus/cpus para simular o upgrade."""
    source = text or ""

    if category == "gpu":
        m = GPU_MODEL_RE.search(source)
        if m:
            model = re.sub(r"\s+", " ", m.group(1)).strip()
            cur.execute(
                """
                SELECT id
                FROM gpus
                WHERE COALESCE(is_integrated, FALSE) = FALSE
                  AND chipset ILIKE %s
                ORDER BY ABS(COALESCE(benchmark_score, 50) - %s) ASC
                LIMIT 1
                """,
                (f"%{model}%", target_score if target_score is not None else 50),
            )
            row = cur.fetchone()
            if row:
                return row["id"]

        if target_score is not None:
            cur.execute(
                """
                SELECT id
                FROM gpus
                WHERE COALESCE(is_integrated, FALSE) = FALSE
                  AND benchmark_score IS NOT NULL
                ORDER BY ABS(benchmark_score - %s) ASC
                LIMIT 1
                """,
                (target_score,),
            )
            row = cur.fetchone()
            if row:
                return row["id"]

    elif category == "cpu":
        m = CPU_MODEL_RE.search(source)
        if m:
            model = re.sub(r"\s+", " ", m.group(1)).strip()
            cur.execute(
                """
                SELECT id
                FROM cpus
                WHERE name ILIKE %s
                ORDER BY ABS(COALESCE(benchmark_score, 50) - %s) ASC
                LIMIT 1
                """,
                (f"%{model}%", target_score if target_score is not None else 50),
            )
            row = cur.fetchone()
            if row:
                return row["id"]

        if target_score is not None:
            cur.execute(
                """
                SELECT id
                FROM cpus
                WHERE benchmark_score IS NOT NULL
                ORDER BY ABS(benchmark_score - %s) ASC
                LIMIT 1
                """,
                (target_score,),
            )
            row = cur.fetchone()
            if row:
                return row["id"]

    return None


def _build_ram_patch(rig, min_ram: int) -> dict:
    """Calcula a configuração de RAM simulada após ativar Dual Channel / atingir o mínimo."""
    target_sticks = max(2, rig.ram_sticks)
    needed_per_stick = max(rig.ram_stick_gb, (min_ram + target_sticks - 1) // target_sticks)
    target_stick_gb = 32
    for size in (4, 8, 16, 32):
        if size >= needed_per_stick:
            target_stick_gb = size
            break
    return {
        "ram_sticks": target_sticks,
        "ram_stick_gb": target_stick_gb,
        "is_dual_channel": True,
    }


def recommend_upgrades(
    cur,
    rig,
    game: dict,
    gpu: dict,
    cpu: dict | None,
    motherboard: dict | None,
    lang: str = "pt",
) -> list[dict]:
    """Seleciona upgrades compatíveis com explicação do motivo e guia de como pesquisar a peça."""
    en = (lang or "pt").lower().startswith("en")
    suggestions: list[dict] = []
    gpu_score = gpu.get("benchmark_score") or 0
    rec_gpu = game.get("rec_gpu_score") or 50
    min_ram = game.get("min_ram_gb") or 16
    min_cpu = game.get("min_cpu_score") or 40
    total_ram = rig.total_ram_gb

    socket = (motherboard.get("socket") if motherboard else None) or infer_cpu_socket(cpu["name"] if cpu else None)
    mobo_slots = (motherboard.get("memory_slots") or motherboard.get("ram_slots")) if motherboard else None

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
            SELECT product_name, brand, category, tier, search_query, target_score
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
        ssd_patch = {"has_ssd": True}
        ssd_reason = (
            f"{game['title']} streams textures and map data continuously. Moving from an HDD to an SSD eliminates map-loading stutters and cuts loading screens up to 4x."
            if en
            else f"{game['title']} carrega texturas e áreas do mapa em tempo real. Sair do HD para um SSD elimina travamentos de streaming e reduz loadings em até 4x."
        )
        ssd_tip = (
            "Check if your motherboard/laptop has a free M.2 NVMe slot (2280). If not, search for a 2.5\" SATA SSD instead. Prioritize new drives with official warranty."
            if en
            else "Confirme se sua placa-mãe ou notebook tem slot M.2 NVMe (2280) livre. Se não tiver, pesquise por \"SSD SATA 2.5 1TB\". Prefira produto novo com garantia."
        )
        rows = fetch_best_curated("ssd")
        if rows:
            suggestions.append(_format_offer(rows[0], ssd_reason, ssd_tip, rig_patch=ssd_patch))
        else:
            q = "SSD NVMe M.2 1TB"
            suggestions.append(_fallback_offer("ssd", "mid", q, ssd_reason, ssd_tip, rig_patch=ssd_patch))

    # 2. Gargalo de RAM (capacidade ou Single Channel)
    if not rig.is_dual_channel or total_ram < min_ram:
        form = "SO-DIMM Notebook" if rig.is_laptop else "Desktop"
        ram_patch = _build_ram_patch(rig, min_ram)

        if not rig.is_dual_channel:
            if gpu.get("is_integrated"):
                reason = (
                    f"Your integrated graphics shares system RAM. Running in Single Channel cuts memory bandwidth in half — adding a matching {rig.ram_type} stick enables Dual Channel and can boost FPS by up to 25–30%."
                    if en
                    else f"Seu vídeo integrado compartilha a memória RAM do sistema. Em Single Channel a largura de banda cai pela metade — ativar Dual Channel ({rig.ram_type}) pode render até 25–30% a mais de FPS."
                )
            else:
                reason = (
                    f"Single Channel limits memory bandwidth and hurts 1% lows. Adding a second {rig.ram_type} stick activates Dual Channel for smoother frametimes."
                    if en
                    else f"Single Channel limita a largura de banda da memória e derruba os 1% lows. Adicionar um 2º pente {rig.ram_type} ativa Dual Channel e estabiliza o frametime."
                )
        else:
            reason = (
                f"{game['title']} requires at least {min_ram}GB of RAM, and you currently have {total_ram}GB. Upgrading prevents heavy disk paging, stuttering, and unexpected crashes."
                if en
                else f"{game['title']} exige no mínimo {min_ram}GB de RAM e você está com {total_ram}GB. Aumentar a memória evita paginação no disco, engasgos severos e fechamentos."
            )

        slot_note = ""
        if mobo_slots and rig.ram_sticks >= mobo_slots:
            slot_note = (
                f" Note: all {mobo_slots} slots on your motherboard are occupied, so you'll need a kit to replace the current sticks."
                if en
                else f" Atenção: todos os {mobo_slots} slots da sua placa-mãe estão ocupados, então será preciso trocar os pentes atuais."
            )

        ram_tip = (
            f"Search specifically for {rig.ram_type} {form} with the same capacity ({rig.ram_stick_gb}GB) and similar MHz frequency as your current stick to ensure Dual Channel compatibility.{slot_note}"
            if en
            else f"Pesquise exatamente por {rig.ram_type} {form}, preferindo a mesma capacidade ({rig.ram_stick_gb}GB) e frequência (MHz) próxima à do seu pente atual para garantir Dual Channel.{slot_note}"
        )

        rows = fetch_best_curated("ram", ram_type=rig.ram_type)
        if rows:
            suggestions.append(_format_offer(rows[0], reason, ram_tip, rig_patch=ram_patch))
        else:
            q = f"Memória RAM {rig.ram_stick_gb}GB {rig.ram_type} 3200MHz {form}"
            suggestions.append(_fallback_offer("ram", "entry", q, reason, ram_tip, rig_patch=ram_patch))

    # 3. Gargalo de GPU (apenas desktop)
    if not rig.is_laptop and gpu_score < rec_gpu:
        gpu_reason = (
            f"Your current GPU ({gpu['chipset']}) sits below the recommended spec for {game['title']}. This upgrade unlocks higher resolution, better textures, and steadier framerates."
            if en
            else f"Sua placa atual ({gpu['chipset']}) fica abaixo do recomendado para {game['title']}. Esse upgrade libera mais resolução, texturas melhores e FPS mais estável."
        )
        gpu_tip = (
            "Search by the exact GPU chipset + VRAM (avoid lower-VRAM cut-down variants). Check that your power supply is at least 550W–650W (80 Plus) and verify the card length fits your case."
            if en
            else "Pesquise pelo modelo exato do chip + VRAM (evite versões capadas com menos VRAM). Confirme se sua fonte tem pelo menos 550W–650W reais (80 Plus) e se o comprimento da placa cabe no gabinete."
        )
        rows = fetch_best_curated(
            "gpu",
            min_score=max(rec_gpu, gpu_score + 15),
            exclude_name=gpu.get("chipset"),
        )
        if rows:
            for r in rows[:2]:
                target_gpu_id = _resolve_hardware_id(
                    cur, "gpu", f"{r['product_name']} {r['search_query']}", r.get("target_score")
                )
                gpu_patch = {"gpu_id": target_gpu_id} if target_gpu_id else None
                suggestions.append(_format_offer(r, gpu_reason, gpu_tip, rig_patch=gpu_patch))
        else:
            q = "Placa de Vídeo RX 7600 8GB" if rec_gpu <= 62 else "Placa de Vídeo RTX 4060 8GB"
            target_gpu_id = _resolve_hardware_id(cur, "gpu", q, max(rec_gpu, gpu_score + 15))
            gpu_patch = {"gpu_id": target_gpu_id} if target_gpu_id else None
            suggestions.append(_fallback_offer("gpu", "mid", q, gpu_reason, gpu_tip, rig_patch=gpu_patch))

    # 4. Gargalo de CPU (somente desktop, socket conhecido e quando há gargalo real)
    cpu_score = (cpu.get("benchmark_score") or 50) if cpu else 50
    if not rig.is_laptop and cpu and socket and cpu_score < min_cpu:
        cpu_reason = (
            f"Your CPU ({cpu['name']}) can bottleneck frame delivery in crowded areas or physics-heavy scenes. This is a drop-in upgrade for your {socket} socket without replacing the motherboard."
            if en
            else f"Seu processador ({cpu['name']}) pode segurar o FPS em áreas com muitos NPCs e física pesada. É um upgrade direto no mesmo socket ({socket}), sem precisar trocar a placa-mãe."
        )
        cpu_tip = (
            f"Search by the exact model name + socket {socket}. Before installing, check your motherboard manufacturer's website to see if a BIOS update is required — and check whether the box includes a cooler."
            if en
            else f"Pesquise pelo modelo exato + socket {socket}. Antes de instalar, confira no site da sua placa-mãe se é necessário atualizar a BIOS e verifique se o anúncio inclui cooler box."
        )
        rows = fetch_best_curated(
            "cpu",
            min_score=max(65, cpu_score + 15),
            sock=socket,
            exclude_name=cpu.get("name"),
        )
        if rows:
            target_cpu_id = _resolve_hardware_id(
                cur, "cpu", f"{rows[0]['product_name']} {rows[0]['search_query']}", rows[0].get("target_score")
            )
            cpu_patch = {"cpu_id": target_cpu_id} if target_cpu_id else None
            suggestions.append(_format_offer(rows[0], cpu_reason, cpu_tip, rig_patch=cpu_patch))

    return suggestions[:4]


def _format_offer(
    row: dict,
    reason: str,
    search_tip: str,
    rig_patch: dict | None = None,
) -> dict:
    search_term = (row.get("search_query") or row["product_name"]).strip()
    return {
        "product_name": row["product_name"],
        "brand": row["brand"],
        "category": row["category"],
        "tier": row["tier"],
        "reason": reason,
        "search_term": search_term,
        "search_tip": search_tip,
        "rig_patch": rig_patch,
    }


def _fallback_offer(
    category: str,
    tier: str,
    query: str,
    reason: str,
    search_tip: str,
    rig_patch: dict | None = None,
) -> dict:
    return {
        "product_name": query,
        "brand": None,
        "category": category,
        "tier": tier,
        "reason": reason,
        "search_term": query,
        "search_tip": search_tip,
        "rig_patch": rig_patch,
    }
