import re
from fastapi import HTTPException
from web.schemas import EvaluateRequest, RigConfig

PCIE_X8_GPU_PATTERN = re.compile(
    r"\b(rx\s*6400|rx\s*6500|rx\s*6600|rx\s*6650|rx\s*7600|rtx\s*4060|rtx\s*5060)\b",
    re.IGNORECASE,
)
PCIE3_CHIPSET_PATTERN = re.compile(
    r"\b(a320|b350|x370|b450|x470|a520|h310|b360|b365|z370|z390|h410|b460)\b",
    re.IGNORECASE,
)


def evaluate_game_for_rig(
    cur,
    game: dict,
    gpu: dict,
    cpu: dict | None,
    rig: RigConfig,
    motherboard: dict | None = None,
):
    gpu_score = gpu["benchmark_score"] or 20
    cpu_score = (cpu["benchmark_score"] or 45) if cpu else 50
    total_ram = rig.total_ram_gb
    ram_below_min = total_ram < game["min_ram_gb"]

    # Multiplicador de largura de banda (Single Channel penaliza fortemente iGPUs e 1% lows)
    channel_multiplier = 1.0
    if not rig.is_dual_channel:
        channel_multiplier = 0.72 if gpu["is_integrated"] else 0.90

    # Penalidade severa de paginação/stuttering quando a RAM está abaixo do mínimo do jogo
    ram_multiplier = 1.0
    if ram_below_min:
        ram_ratio = total_ram / max(game["min_ram_gb"], 1)
        ram_multiplier = max(0.35, min(0.65, ram_ratio * 0.75))

    # Diagnóstico de saúde por componente (para o card "Gargalos & Saúde do PC")
    health_checks = []
    bottlenecks = []

    if gpu_score < game["min_gpu_score"]:
        msg = f"Score {gpu_score} abaixo do mínimo ({game['min_gpu_score']}) para {game['title']}."
        bottlenecks.append(msg)
        health_checks.append({"component": "GPU", "label": gpu["chipset"], "status": "error", "detail": msg})
    elif gpu_score < game["rec_gpu_score"]:
        health_checks.append({
            "component": "GPU",
            "label": gpu["chipset"],
            "status": "warning",
            "detail": f"Roda com ajustes gráficos (Score {gpu_score} / Rec. {game['rec_gpu_score']}).",
        })
    else:
        health_checks.append({
            "component": "GPU",
            "label": gpu["chipset"],
            "status": "ok",
            "detail": f"Folga gráfica para 1080p+ (Score {gpu_score}).",
        })

    if cpu:
        if cpu_score < game["min_cpu_score"]:
            msg = f"Pode limitar o FPS em cenas com muitos NPCs (Score {cpu_score})."
            bottlenecks.append(f"CPU {cpu['name']}: {msg}")
            health_checks.append({"component": "CPU", "label": cpu["name"], "status": "error", "detail": msg})
        else:
            health_checks.append({
                "component": "CPU",
                "label": cpu["name"],
                "status": "ok",
                "detail": f"Processamento equilibrado (Score {cpu_score}).",
            })

    mobo_slots = None
    mobo_max_ram = None
    mobo_socket = None
    mobo_name = None

    if motherboard:
        mobo_name = motherboard.get("name")
        mobo_socket = motherboard.get("socket")
        mobo_slots = motherboard.get("memory_slots") or motherboard.get("ram_slots")
        mobo_max_ram = motherboard.get("max_memory_gb") or motherboard.get("max_memory")

        mobo_issues = []
        if mobo_slots and rig.ram_sticks > mobo_slots:
            mobo_issues.append(f"Você informou {rig.ram_sticks} pentes, mas esta placa-mãe possui apenas {mobo_slots} slots.")
        if mobo_max_ram and total_ram > mobo_max_ram:
            mobo_issues.append(f"Total de {total_ram}GB excede o máximo suportado pela placa ({mobo_max_ram}GB).")

        has_pcie3_x8_limit = bool(
            mobo_name
            and PCIE3_CHIPSET_PATTERN.search(mobo_name)
            and PCIE_X8_GPU_PATTERN.search(gpu["chipset"] or "")
        )

        if mobo_issues:
            msg = " ".join(mobo_issues)
            bottlenecks.append(f"Placa-Mãe: {msg}")
            health_checks.append({"component": "Placa-Mãe", "label": mobo_name, "status": "error", "detail": msg})
        elif has_pcie3_x8_limit:
            msg = (
                f"Chipset PCIe 3.0 com GPU x8 ({gpu['chipset']}). Pode haver pequena perda (~3–8% FPS) "
                "se a VRAM ficar próxima do limite — mantenha texturas dentro da folga da placa."
            )
            health_checks.append({"component": "Placa-Mãe", "label": mobo_name, "status": "warning", "detail": msg})
        else:
            meta = [
                f"Socket {mobo_socket}" if mobo_socket else None,
                f"{mobo_slots} slots RAM" if mobo_slots else None,
                f"até {mobo_max_ram}GB" if mobo_max_ram else None,
            ]
            detail = " · ".join([m for m in meta if m]) or "Compatível com o restante do setup."
            health_checks.append({"component": "Placa-Mãe", "label": mobo_name, "status": "ok", "detail": detail})

    ram_label = f"{total_ram}GB ({rig.ram_sticks}x{rig.ram_stick_gb}GB) {rig.ram_type} • {'Dual' if rig.is_dual_channel else 'Single'} Channel"
    if ram_below_min:
        extra = (
            f" Todos os {mobo_slots} slots da placa estão ocupados (será necessário substituir os pentes)."
            if mobo_slots and rig.ram_sticks >= mobo_slots
            else ""
        )
        msg = f"Abaixo do mínimo ({game['min_ram_gb']}GB). Risco alto de travamentos, quedas bruscas de FPS e fechamento.{extra}"
        bottlenecks.append(f"RAM insuficiente ({total_ram}GB / mínimo {game['min_ram_gb']}GB).")
        health_checks.append({"component": "RAM", "label": ram_label, "status": "error", "detail": msg})
    elif not rig.is_dual_channel:
        impacto = "até 28% menos FPS em vídeo integrado" if gpu["is_integrated"] else "quedas nos 1% lows (~10% FPS)"
        msg = f"Single Channel detectado ({impacto}). Adicionar um 2º pente de {rig.ram_stick_gb}GB {rig.ram_type} ativa Dual Channel."
        bottlenecks.append(msg)
        health_checks.append({"component": "RAM", "label": ram_label, "status": "warning", "detail": msg})
    else:
        health_checks.append({
            "component": "RAM",
            "label": ram_label,
            "status": "ok",
            "detail": "Dual Channel ativo com boa largura de banda.",
        })

    if game["requires_ssd"] and not rig.has_ssd:
        msg = "Jogo exige SSD — rodar em HD causa engasgos no carregamento de mapa."
        bottlenecks.append(msg)
        health_checks.append({"component": "Storage", "label": "HDD", "status": "error", "detail": msg})
    else:
        health_checks.append({
            "component": "Storage",
            "label": "SSD" if rig.has_ssd else "HDD",
            "status": "ok",
            "detail": "Carregamento rápido de assets." if rig.has_ssd else "Compatível com HDD.",
        })

    # Veredito inicial baseado nos requisitos
    effective_gpu = gpu_score * channel_multiplier
    if effective_gpu >= game["rec_gpu_score"] and not ram_below_min and (rig.has_ssd or not game["requires_ssd"]):
        verdict, verdict_level = "RODA LISO", "great"
    elif effective_gpu >= game["min_gpu_score"] and not ram_below_min:
        verdict, verdict_level = "JOGÁVEL COM AJUSTES", "playable"
    else:
        verdict, verdict_level = "ABAIXO DO MÍNIMO", "low"

    # Perfil mais próximo no banco (só usa se a diferença de score for <= 25)
    cur.execute(
        """
        SELECT gp.*, g.benchmark_score AS profile_gpu_score
        FROM game_profiles gp
        LEFT JOIN gpus g ON g.id = gp.gpu_id
        WHERE gp.game_id = %s
          AND ABS(COALESCE(g.benchmark_score, 50) - %s) <= 25
        ORDER BY ABS(COALESCE(g.benchmark_score, 50) - %s) ASC
        LIMIT 1
        """,
        (game["id"], gpu_score, gpu_score),
    )
    profile = cur.fetchone()

    if profile:
        ref_score = profile["profile_gpu_score"] or gpu_score
        ratio = max(0.45, min(1.75, effective_gpu / max(ref_score, 1)))
        estimated_fps = max(12, min(240, round(profile["estimated_fps"] * ratio * ram_multiplier)))
        settings = dict(profile["settings_json"])
        resolution = profile["target_resolution"]
        api = profile["graphics_api"]
        upscaler = profile["upscaler"]
        notes = profile["tweaks_notes"]
        exact_profile = profile["gpu_id"] == gpu["id"]
    else:
        ratio = effective_gpu / max(game["rec_gpu_score"], 1)
        estimated_fps = max(12, min(240, round(65 * ratio * ram_multiplier)))

        if estimated_fps < 28 or verdict_level == "low":
            resolution = "1280x720" if effective_gpu < game["rec_gpu_score"] else "1920x1080"
            preset = "Low"
            upscaler = "FSR / DLSS Performance" if effective_gpu < game["rec_gpu_score"] else "FSR / DLSS Quality"
        elif effective_gpu >= 85 and not ram_below_min:
            resolution = "2560x1440"
            preset = "Ultra"
            upscaler = "Nativo / DLAA"
        elif effective_gpu >= game["rec_gpu_score"]:
            resolution = "1920x1080"
            preset = "High"
            upscaler = "Nativo"
        else:
            resolution = "1280x720"
            preset = "Low / Medium"
            upscaler = "FSR / DLSS Quality"

        api = "DX12 / Vulkan"
        vram = gpu["vram_gb"] or 0
        if ram_below_min or estimated_fps < 28:
            tex_quality = "Low" if (vram < 6 or ram_below_min) else "Medium"
            shadow_quality = "Low"
            vol_quality = "Low"
            rt_setting = "Off"
        else:
            tex_quality = "Ultra" if vram >= 12 else ("High" if vram >= 8 else "Medium")
            shadow_quality = preset if verdict_level == "great" else "Medium"
            vol_quality = "High" if effective_gpu >= 85 else "Medium"
            rt_setting = "On (High)" if effective_gpu >= 88 else "Off"

        settings = {
            "Preset Base": preset,
            "Texture Quality": tex_quality,
            "Shadow Quality": shadow_quality,
            "Volumetric Lighting": vol_quality,
            "Ray Tracing": rt_setting,
        }
        notes = "Preset calibrado dinamicamente para o tier de performance, VRAM e memória do sistema."
        exact_profile = False

    # Garante coerência final: abaixo de 28 FPS nunca pode ser marcado como "Jogável"
    if estimated_fps < 28:
        verdict, verdict_level = "ABAIXO DO MÍNIMO", "low"

    if ram_below_min:
        notes += f" Atenção: com apenas {total_ram}GB de RAM (mínimo {game['min_ram_gb']}GB), o jogo sofrerá com travamentos severos e pode fechar sozinho — feche todos os programas em segundo plano."

    # Recomendações de upgrade compatíveis
    upgrades = []
    if rig.is_laptop:
        form_factor = "laptop"
    elif motherboard is not None:
        form_factor = "desktop"
    elif cpu is not None:
        form_factor = "laptop" if cpu["is_laptop"] else "desktop"
    else:
        form_factor = "laptop" if gpu["is_laptop"] else "desktop"

    if effective_gpu < game["rec_gpu_score"]:
        if form_factor == "desktop":
            cur.execute(
                """
                SELECT * FROM upgrade_recommendations
                WHERE category = 'gpu' AND min_score_provided >= %s
                ORDER BY min_score_provided ASC LIMIT 2
                """,
                (game["rec_gpu_score"],),
            )
        else:
            cur.execute("SELECT * FROM upgrade_recommendations WHERE category = 'laptop' LIMIT 1")
        upgrades.extend(cur.fetchall())

    if total_ram < max(16, game["min_ram_gb"]) or not rig.is_dual_channel:
        cur.execute(
            """
            SELECT * FROM upgrade_recommendations
            WHERE category = 'ram' AND target_ram_type = %s AND target_form_factor = %s
            LIMIT 1
            """,
            (rig.ram_type, form_factor),
        )
        ram_up = cur.fetchone()
        if ram_up:
            upgrades.append(ram_up)

    if game["requires_ssd"] and not rig.has_ssd:
        cur.execute("SELECT * FROM upgrade_recommendations WHERE category = 'ssd' LIMIT 1")
        ssd_up = cur.fetchone()
        if ssd_up:
            upgrades.append(ssd_up)

    return {
        "game_slug": game["slug"],
        "game": game["title"],
        "steam_appid": game["steam_appid"],
        "verdict": verdict,
        "verdict_level": verdict_level,
        "estimated_fps": estimated_fps,
        "resolution": resolution,
        "graphics_api": api,
        "upscaler": upscaler,
        "exact_profile": exact_profile,
        "settings": settings,
        "tweaks_notes": notes,
        "bottlenecks": bottlenecks,
        "health_checks": health_checks,
        "rig_summary": {
            "gpu_name": gpu["chipset"],
            "gpu_score": gpu_score,
            "vram_gb": float(gpu["vram_gb"]) if gpu["vram_gb"] else None,
            "cpu_name": cpu["name"] if cpu else None,
            "motherboard_name": mobo_name,
            "motherboard_socket": mobo_socket,
            "motherboard_slots": mobo_slots,
            "ram_label": ram_label,
            "is_dual_channel": rig.is_dual_channel,
            "has_ssd": rig.has_ssd,
            "is_laptop": rig.is_laptop,
        },
        "upgrades": upgrades,
    }


def run_single_evaluation(cur, req: EvaluateRequest):
    cur.execute("SELECT * FROM games WHERE slug = %s", (req.game_slug,))
    game = cur.fetchone()
    if not game:
        raise HTTPException(status_code=404, detail="Jogo não encontrado")

    cur.execute("SELECT * FROM gpus WHERE id = %s", (req.gpu_id,))
    gpu = cur.fetchone()
    if not gpu:
        raise HTTPException(status_code=404, detail="GPU não encontrada")

    cpu = None
    if req.cpu_id:
        cur.execute("SELECT * FROM cpus WHERE id = %s", (req.cpu_id,))
        cpu = cur.fetchone()

    mobo = None
    if req.motherboard_id:
        cur.execute("SELECT * FROM motherboards WHERE id = %s", (req.motherboard_id,))
        mobo = cur.fetchone()

    return evaluate_game_for_rig(cur, game, gpu, cpu, req, motherboard=mobo)
