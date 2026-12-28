import re
from fastapi import HTTPException
from web.schemas import EvaluateRequest, RigConfig
from web.services.upgrades import recommend_upgrades

PCIE_X8_GPU_PATTERN = re.compile(
    r"\b(rx\s*6400|rx\s*6500|rx\s*6600|rx\s*6650|rx\s*7600|rtx\s*4060|rtx\s*5060)\b",
    re.IGNORECASE,
)
PCIE3_CHIPSET_PATTERN = re.compile(
    r"\b(a320|b350|x370|b450|x470|a520|h310|b360|b365|z370|z390|h410|b460)\b",
    re.IGNORECASE,
)

VALID_FPS_TARGETS = {"quality", "balanced", "competitive"}


def _step_setting(value: str, direction: int) -> str:
    """Sobe (+1) ou desce (-1) um nível em settings comuns de qualidade."""
    levels = ["Low", "Medium", "High", "Ultra"]
    low_map = {lvl.lower(): i for i, lvl in enumerate(levels)}
    v = (value or "").strip()
    if v.lower() in low_map:
        idx = max(0, min(len(levels) - 1, low_map[v.lower()] + direction))
        return levels[idx]
    if "low / medium" in v.lower():
        return "Medium" if direction > 0 else "Low"
    if "medium / high" in v.lower():
        return "High" if direction > 0 else "Medium"
    return v


def _estimate_realistic_fps(
    effective_gpu: float,
    rec_gpu_score: float,
    cpu_score: float,
    ram_multiplier: float,
    is_integrated: bool,
) -> int:
    """Curva não-linear realista que evita FPS inflado em iGPUs e jogos leves."""
    ratio = effective_gpu / max(rec_gpu_score, 1)

    if ratio < 1.0:
        base_fps = 58.0 * (ratio ** 1.18)
    else:
        exp = 0.48 if is_integrated else 0.62
        anchor = 55.0 if is_integrated else 60.0
        base_fps = anchor * (ratio ** exp)

    fps = round(base_fps * ram_multiplier)

    # Teto físico coerente com CPU e largura de banda de iGPU
    cpu_cap = max(55, min(240, round(cpu_score * 2.2)))
    if is_integrated:
        igpu_cap = 144 if rec_gpu_score <= 6 else 110
        fps = min(fps, igpu_cap, cpu_cap)
    else:
        fps = min(fps, cpu_cap, 240)

    return max(12, fps)


def _apply_fps_target(
    fps_target: str,
    estimated_fps: int,
    resolution: str,
    upscaler: str,
    settings: dict,
    notes: str,
    cpu_score: int,
    effective_gpu: float,
    vram: float,
    ram_below_min: bool,
    supports_upscaler: bool,
    en: bool,
):
    """Recalibra resolução, upscaler, settings e FPS conforme o alvo do jogador."""
    if fps_target == "balanced":
        return estimated_fps, resolution, upscaler, settings, notes

    new_settings = dict(settings)
    res = resolution
    up = upscaler
    fps = estimated_fps

    if fps_target == "quality":
        if res == "1280x720" and effective_gpu >= 28 and not ram_below_min:
            res = "1920x1080"
            fps = round(fps * 0.72)
        elif res == "1920x1080" and effective_gpu >= 72 and vram >= 8 and not ram_below_min:
            res = "2560x1440"
            fps = round(fps * 0.75)
        else:
            fps = round(fps * 0.82)

        if supports_upscaler:
            if "performance" in (up or "").lower() or "balanced" in (up or "").lower():
                up = "FSR / DLSS Quality"
            elif "quality" in (up or "").lower() and effective_gpu >= 65:
                up = "Native / DLAA" if en else "Nativo / DLAA"

        for key, val in list(new_settings.items()):
            k = key.lower()
            if "ray tracing" in k:
                if effective_gpu >= 75 and vram >= 8 and not ram_below_min:
                    new_settings[key] = "On (Medium)" if "off" in str(val).lower() else val
            elif "texture" in k and vram < 6:
                continue
            else:
                new_settings[key] = _step_setting(str(val), +1)

        fps = max(12, min(240, fps))
        extra_note = (
            " Quality Mode (30+ FPS): prioritizes sharper resolution and visual fidelity; consider locking FPS to 30 or 40 for steady frametimes."
            if en
            else " Modo Qualidade (30+ FPS): prioriza nitidez e fidelidade visual; travar o FPS em 30 ou 40 ajuda a manter o frametime constante."
        )
        return fps, res, up, new_settings, notes + extra_note

    if fps_target == "competitive":
        if res == "2560x1440":
            res = "1920x1080"
            fps = round(fps * 1.48)
        elif res == "1920x1080" and effective_gpu < 42:
            res = "1280x720"
            fps = round(fps * 1.45)
        else:
            fps = round(fps * 1.32)

        if supports_upscaler:
            up = "FSR / DLSS Performance" if effective_gpu < 78 else "FSR / DLSS Balanced"

        for key, val in list(new_settings.items()):
            k = key.lower()
            if "ray tracing" in k:
                new_settings[key] = "Off"
            elif any(w in k for w in ("shadow", "volumetric", "fog", "reflection", "ambient", "post")):
                new_settings[key] = "Low"
            elif "preset" in k:
                new_settings[key] = "Low (Competitive)" if en else "Low (Competitivo)"
            elif "texture" in k:
                new_settings[key] = "Medium" if vram >= 6 and not ram_below_min else "Low"
            else:
                new_settings[key] = _step_setting(str(val), -1)

        cpu_fps_cap = max(55, min(240, round(cpu_score * 2.2)))
        fps = max(15, min(cpu_fps_cap, fps))
        extra_note = (
            " Competitive Mode (120+ FPS): lowers heavy lighting/shadow effects to maximize framerate and minimize input lag (enable Reflex / Anti-Lag if available)."
            if en
            else " Modo Competitivo (120+ FPS): reduz sombras e efeitos pesados para maximizar FPS e diminuir input lag (ative NVIDIA Reflex / AMD Anti-Lag se disponível)."
        )
        return fps, res, up, new_settings, notes + extra_note

    return estimated_fps, resolution, upscaler, settings, notes


def evaluate_game_for_rig(
    cur,
    game: dict,
    gpu: dict,
    cpu: dict | None,
    rig: RigConfig,
    motherboard: dict | None = None,
    include_upgrades: bool = True,
):
    lang = (getattr(rig, "lang", "pt") or "pt").lower()
    en = lang.startswith("en")

    raw_target = (getattr(rig, "fps_target", "balanced") or "balanced").lower()
    fps_target = raw_target if raw_target in VALID_FPS_TARGETS else "balanced"

    gpu_score = gpu["benchmark_score"] or 20
    cpu_score = (cpu["benchmark_score"] or 45) if cpu else 50
    is_integrated = bool(gpu.get("is_integrated"))
    is_laptop_gpu = bool(gpu.get("is_laptop") or rig.is_laptop)
    total_ram = rig.total_ram_gb
    ram_below_min = total_ram < game["min_ram_gb"]

    # Multiplicador de largura de banda (Single Channel penaliza fortemente iGPUs e 1% lows)
    channel_multiplier = 1.0
    if not rig.is_dual_channel:
        channel_multiplier = 0.72 if is_integrated else 0.90

    # Eficiência real em jogos sustentados (iGPUs sofrem limite de TDP e memória compartilhada)
    platform_multiplier = 0.72 if is_integrated else (0.90 if is_laptop_gpu else 1.0)

    # Penalidade severa de paginação/stuttering quando a RAM está abaixo do mínimo do jogo
    ram_multiplier = 1.0
    if ram_below_min:
        ram_ratio = total_ram / max(game["min_ram_gb"], 1)
        ram_multiplier = max(0.35, min(0.65, ram_ratio * 0.75))

    effective_gpu = gpu_score * channel_multiplier * platform_multiplier

    # Diagnóstico de saúde por componente (sem jargão interno de score)
    health_checks = []
    bottlenecks = []

    if effective_gpu < game["min_gpu_score"]:
        msg = (
            f"Below the minimum required for {game['title']}. You'll need to lower resolution and graphics to minimum."
            if en
            else f"Abaixo do mínimo exigido por {game['title']}. Vai precisar reduzir resolução e gráficos ao mínimo."
        )
        bottlenecks.append(msg)
        health_checks.append({"component": "GPU", "label": gpu["chipset"], "status": "error", "detail": msg})
    elif effective_gpu < game["rec_gpu_score"]:
        health_checks.append({
            "component": "GPU",
            "label": gpu["chipset"],
            "status": "warning",
            "detail": (
                f"Meets the minimum for {game['title']}, but falls short of recommended — needs graphics tweaks for stable FPS."
                if en
                else f"Atende o mínimo de {game['title']}, mas fica abaixo do recomendado — pede ajustes gráficos para manter o FPS estável."
            ),
        })
    else:
        health_checks.append({
            "component": "GPU",
            "label": gpu["chipset"],
            "status": "ok",
            "detail": (
                f"Above the recommended spec for {game['title']}, with headroom for 1080p or higher."
                if en
                else f"Acima do recomendado para {game['title']}, com folga para jogar em 1080p ou mais."
            ),
        })

    if cpu:
        if cpu_score < game["min_cpu_score"]:
            msg = (
                "Below recommended — may cause FPS drops in crowded areas, heavy physics, or open-world scenes."
                if en
                else "Abaixo do recomendado — pode causar quedas de FPS em áreas com muitos NPCs, física pesada ou mundo aberto."
            )
            bottlenecks.append(f"CPU {cpu['name']}: {msg}")
            health_checks.append({"component": "CPU", "label": cpu["name"], "status": "error", "detail": msg})
        else:
            health_checks.append({
                "component": "CPU",
                "label": cpu["name"],
                "status": "ok",
                "detail": (
                    "Handles the game comfortably without holding back your GPU."
                    if en
                    else "Dá conta do jogo com folga, sem segurar a placa de vídeo."
                ),
            })

    mobo_slots = None
    mobo_max_ram = None
    mobo_socket = None
    mobo_name = None

    if motherboard:
        mobo_comp = "Motherboard" if en else "Placa-Mãe"
        mobo_name = motherboard.get("name")
        mobo_socket = motherboard.get("socket")
        mobo_slots = motherboard.get("memory_slots") or motherboard.get("ram_slots")
        mobo_max_ram = motherboard.get("max_memory_gb") or motherboard.get("max_memory")

        mobo_issues = []
        if mobo_slots and rig.ram_sticks > mobo_slots:
            mobo_issues.append(
                f"You entered {rig.ram_sticks} sticks, but this motherboard only has {mobo_slots} slots."
                if en
                else f"Você informou {rig.ram_sticks} pentes, mas esta placa-mãe possui apenas {mobo_slots} slots."
            )
        if mobo_max_ram and total_ram > mobo_max_ram:
            mobo_issues.append(
                f"Total of {total_ram}GB exceeds the motherboard's maximum supported capacity ({mobo_max_ram}GB)."
                if en
                else f"Total de {total_ram}GB excede o máximo suportado pela placa ({mobo_max_ram}GB)."
            )

        has_pcie3_x8_limit = bool(
            mobo_name
            and PCIE3_CHIPSET_PATTERN.search(mobo_name)
            and PCIE_X8_GPU_PATTERN.search(gpu["chipset"] or "")
        )

        if mobo_issues:
            msg = " ".join(mobo_issues)
            bottlenecks.append(f"{mobo_comp}: {msg}")
            health_checks.append({"component": mobo_comp, "label": mobo_name, "status": "error", "detail": msg})
        elif has_pcie3_x8_limit:
            msg = (
                f"PCIe 3.0 chipset with an x8 GPU ({gpu['chipset']}). Minor FPS loss (~3–8%) may occur "
                "if VRAM nears its limit — keep textures within comfortable headroom."
                if en
                else (
                    f"Chipset PCIe 3.0 com GPU x8 ({gpu['chipset']}). Pode haver pequena perda (~3–8% FPS) "
                    "se a VRAM ficar próxima do limite — mantenha texturas dentro da folga da placa."
                )
            )
            health_checks.append({"component": mobo_comp, "label": mobo_name, "status": "warning", "detail": msg})
        else:
            meta = [
                f"Socket {mobo_socket}" if mobo_socket else None,
                (f"{mobo_slots} RAM slots" if en else f"{mobo_slots} slots RAM") if mobo_slots else None,
                (f"up to {mobo_max_ram}GB" if en else f"até {mobo_max_ram}GB") if mobo_max_ram else None,
            ]
            fallback_detail = "Compatible with the rest of your setup." if en else "Compatível com o restante do setup."
            detail = " · ".join([m for m in meta if m]) or fallback_detail
            health_checks.append({"component": mobo_comp, "label": mobo_name, "status": "ok", "detail": detail})

    ram_label = f"{total_ram}GB ({rig.ram_sticks}x{rig.ram_stick_gb}GB) {rig.ram_type} • {'Dual' if rig.is_dual_channel else 'Single'} Channel"
    if ram_below_min:
        if mobo_slots and rig.ram_sticks >= mobo_slots:
            extra = (
                f" All {mobo_slots} motherboard slots are occupied (existing sticks will need to be replaced)."
                if en
                else f" Todos os {mobo_slots} slots da placa estão ocupados (será necessário substituir os pentes)."
            )
        else:
            extra = ""

        msg = (
            f"Below minimum ({game['min_ram_gb']}GB). High risk of severe stuttering, sudden FPS drops, and crashes.{extra}"
            if en
            else f"Abaixo do mínimo ({game['min_ram_gb']}GB). Risco alto de travamentos, quedas bruscas de FPS e fechamento.{extra}"
        )
        bottlenecks.append(
            f"Insufficient RAM ({total_ram}GB / minimum {game['min_ram_gb']}GB)."
            if en
            else f"RAM insuficiente ({total_ram}GB / mínimo {game['min_ram_gb']}GB)."
        )
        health_checks.append({"component": "RAM", "label": ram_label, "status": "error", "detail": msg})
    elif not rig.is_dual_channel:
        if en:
            impacto = "up to 28% lower FPS on integrated graphics" if is_integrated else "1% low drops (~10% FPS)"
            msg = f"Single Channel detected ({impacto}). Adding a 2nd {rig.ram_stick_gb}GB {rig.ram_type} stick enables Dual Channel."
        else:
            impacto = "até 28% menos FPS em vídeo integrado" if is_integrated else "quedas nos 1% lows (~10% FPS)"
            msg = f"Single Channel detectado ({impacto}). Adicionar um 2º pente de {rig.ram_stick_gb}GB {rig.ram_type} ativa Dual Channel."
        bottlenecks.append(msg)
        health_checks.append({"component": "RAM", "label": ram_label, "status": "warning", "detail": msg})
    else:
        health_checks.append({
            "component": "RAM",
            "label": ram_label,
            "status": "ok",
            "detail": (
                "Dual Channel active with solid memory bandwidth."
                if en
                else "Dual Channel ativo com boa largura de banda."
            ),
        })

    if game["requires_ssd"] and not rig.has_ssd:
        msg = (
            "Game requires an SSD — running on an HDD causes map streaming stutters."
            if en
            else "Jogo exige SSD — rodar em HD causa engasgos no carregamento de mapa."
        )
        bottlenecks.append(msg)
        health_checks.append({"component": "Storage", "label": "HDD", "status": "error", "detail": msg})
    else:
        detail = (
            ("Fast asset streaming." if rig.has_ssd else "HDD compatible.")
            if en
            else ("Carregamento rápido de assets." if rig.has_ssd else "Compatível com HDD.")
        )
        health_checks.append({
            "component": "Storage",
            "label": "SSD" if rig.has_ssd else "HDD",
            "status": "ok",
            "detail": detail,
        })

    # Veredito inicial baseado nos requisitos
    if effective_gpu >= game["rec_gpu_score"] and not ram_below_min and (rig.has_ssd or not game["requires_ssd"]):
        verdict = "RUNS SMOOTHLY" if en else "RODA LISO"
        verdict_level = "great"
    elif effective_gpu >= game["min_gpu_score"] and not ram_below_min:
        verdict = "PLAYABLE WITH TWEAKS" if en else "JOGÁVEL COM AJUSTES"
        verdict_level = "playable"
    else:
        verdict = "BELOW MINIMUM" if en else "ABAIXO DO MÍNIMO"
        verdict_level = "low"

    # Perfil mais próximo no banco (separa iGPU vs. GPU dedicada; tolerância <= 25)
    cur.execute(
        """
        SELECT gp.*, g.benchmark_score AS profile_gpu_score
        FROM game_profiles gp
        JOIN gpus g ON g.id = gp.gpu_id
        WHERE gp.game_id = %s
          AND COALESCE(g.is_integrated, FALSE) = %s
          AND ABS(COALESCE(g.benchmark_score, 50) - %s) <= 25
        ORDER BY (gp.gpu_id = %s) DESC, ABS(COALESCE(g.benchmark_score, 50) - %s) ASC
        LIMIT 1
        """,
        (game["id"], is_integrated, gpu_score, gpu["id"], gpu_score),
    )
    profile = cur.fetchone()
    vram = float(gpu["vram_gb"] or 0)

    if profile:
        ref_score = (profile["profile_gpu_score"] or gpu_score) * platform_multiplier
        ratio = max(0.45, min(1.65, effective_gpu / max(ref_score, 1)))
        estimated_fps = max(12, min(240, round(profile["estimated_fps"] * ratio * ram_multiplier)))
        settings = dict(profile["settings_json"])
        resolution = profile["target_resolution"]
        api = profile["graphics_api"] or None
        upscaler = profile["upscaler"] or ("Native" if en else "Nativo")
        supports_upscaler = bool(
            upscaler and not any(w in upscaler.lower() for w in ("n/a", "none", "nenhum"))
        )
        notes = profile["tweaks_notes"]
        exact_profile = profile["gpu_id"] == gpu["id"]
    else:
        rec_score = float(game["rec_gpu_score"] or 20)
        is_light_game = rec_score <= 15 and int(game["min_ram_gb"] or 8) <= 8 and not bool(game["requires_ssd"])
        is_heavy_aaa = rec_score >= 42 or (bool(game["requires_ssd"]) and rec_score >= 30)
        supports_upscaler = not is_light_game

        estimated_fps = _estimate_realistic_fps(
            effective_gpu=effective_gpu,
            rec_gpu_score=rec_score,
            cpu_score=cpu_score,
            ram_multiplier=ram_multiplier,
            is_integrated=is_integrated,
        )

        if estimated_fps < 28 or verdict_level == "low":
            resolution = "1280x720" if effective_gpu < rec_score else "1920x1080"
            preset = "Low"
            upscaler = (
                ("FSR / DLSS Performance" if effective_gpu < rec_score else "FSR / DLSS Quality")
                if supports_upscaler
                else ("Native" if en else "Nativo")
            )
        elif effective_gpu >= 85 and not ram_below_min:
            resolution = "2560x1440"
            preset = "Ultra"
            upscaler = ("Native / DLAA" if en else "Nativo / DLAA") if supports_upscaler else ("Native" if en else "Nativo")
        elif effective_gpu >= rec_score:
            resolution = "1920x1080"
            preset = "High"
            upscaler = "Native" if en else "Nativo"
        else:
            resolution = "1280x720"
            preset = "Low / Medium"
            upscaler = "FSR / DLSS Quality" if supports_upscaler else ("Native" if en else "Nativo")

        # Sem perfil verificado, não afirma DX12 / Vulkan indevidamente
        api = None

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
        }
        if not is_light_game:
            settings["Volumetric Lighting"] = vol_quality
        if is_heavy_aaa:
            settings["Ray Tracing"] = rt_setting

        notes = (
            "Settings automatically tailored to your GPU performance level, VRAM, and system memory."
            if en
            else "Configuração ajustada automaticamente para o nível da sua placa de vídeo, VRAM e memória RAM."
        )
        exact_profile = False

    # Aplica recalibração dinâmica do Alvo de FPS (30 Qualidade / 60 Equilibrado / 120+ Competitivo)
    estimated_fps, resolution, upscaler, settings, notes = _apply_fps_target(
        fps_target=fps_target,
        estimated_fps=estimated_fps,
        resolution=resolution,
        upscaler=upscaler,
        settings=settings,
        notes=notes,
        cpu_score=cpu_score,
        effective_gpu=effective_gpu,
        vram=vram,
        ram_below_min=ram_below_min,
        supports_upscaler=supports_upscaler,
        en=en,
    )

    # Garante coerência final: abaixo de 28 FPS nunca pode ser marcado como "Jogável"
    if estimated_fps < 28:
        verdict = "BELOW MINIMUM" if en else "ABAIXO DO MÍNIMO"
        verdict_level = "low"
    elif estimated_fps < 50 and verdict_level == "great":
        verdict = "PLAYABLE WITH TWEAKS" if en else "JOGÁVEL COM AJUSTES"
        verdict_level = "playable"

    if ram_below_min:
        notes += (
            f" Warning: with only {total_ram}GB of RAM (minimum {game['min_ram_gb']}GB), the game will experience severe stuttering and may crash — close all background apps."
            if en
            else f" Atenção: com apenas {total_ram}GB de RAM (mínimo {game['min_ram_gb']}GB), o jogo sofrerá com travamentos severos e pode fechar sozinho — feche todos os programas em segundo plano."
        )

    upgrades = (
        recommend_upgrades(
            cur=cur,
            rig=rig,
            game=game,
            gpu=gpu,
            cpu=cpu,
            motherboard=motherboard,
            lang=lang,
        )
        if include_upgrades
        else []
    )

    is_steam_estimate = bool(game.get("steam_appid")) and not bool(game.get("is_calibrated")) and not exact_profile

    return {
        "game_slug": game["slug"],
        "game": game["title"],
        "steam_appid": game["steam_appid"],
        "is_steam_estimate": is_steam_estimate,
        "supports_upscaler": supports_upscaler,
        "fps_target": fps_target,
        "verdict": verdict,
        "verdict_level": verdict_level,
        "estimated_fps": estimated_fps,
        "resolution": resolution,
        "graphics_api": api,
        "upscaler": upscaler,
        "exact_profile": exact_profile and fps_target == "balanced",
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
    en = (getattr(req, "lang", "pt") or "pt").lower().startswith("en")

    cur.execute("SELECT * FROM games WHERE slug = %s", (req.game_slug,))
    game = cur.fetchone()
    if not game:
        raise HTTPException(status_code=404, detail="Game not found" if en else "Jogo não encontrado")

    cur.execute("SELECT * FROM gpus WHERE id = %s", (req.gpu_id,))
    gpu = cur.fetchone()
    if not gpu:
        raise HTTPException(status_code=404, detail="GPU not found" if en else "GPU não encontrada")

    cpu = None
    if req.cpu_id:
        cur.execute("SELECT * FROM cpus WHERE id = %s", (req.cpu_id,))
        cpu = cur.fetchone()

    mobo = None
    if req.motherboard_id:
        cur.execute("SELECT * FROM motherboards WHERE id = %s", (req.motherboard_id,))
        mobo = cur.fetchone()

    return evaluate_game_for_rig(cur, game, gpu, cpu, req, motherboard=mobo, include_upgrades=True)
