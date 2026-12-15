import csv
import io
import math
import re
from fastapi import HTTPException
from web.schemas import AnalyzeLogRequest


def _to_float(val: str | None) -> float | None:
    if not val:
        return None
    s = val.strip()
    if not s or s.upper() in {"N/A", "NA", "-", "NAN", "INF"}:
        return None
    try:
        v = float(s.replace(",", "."))
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return ordered[int(k)]
    return ordered[f] * (c - k) + ordered[c] * (k - f)


def _classify_sensor(name: str) -> str | None:
    """Mapeia nomes de sensores do MSI Afterburner (PT-BR e EN) para chaves padronizadas."""
    low = (name or "").strip().lower()
    if not low:
        return None

    # FPS / Frametime
    if "framerate" in low or "taxa de quadros" in low or low == "fps":
        return "fps"
    if "frametime" in low or "tempo de quadro" in low:
        return "frametime_ms"

    # GPU
    if (
        "gpu" in low
        and ("usage" in low or "uso" in low or "utilização" in low or "utilizacao" in low)
        and "memory" not in low
        and "memória" not in low
        and "memoria" not in low
        and "bus" not in low
        and "fb" not in low
        and "vid" not in low
    ):
        return "gpu_usage"
    if "gpu" in low and ("temp" in low or "temperatura" in low):
        return "gpu_temp"
    if (
        "core clock" in low
        or "clock do núcleo" in low
        or "clock do nucleo" in low
        or (
            "gpu" in low
            and ("clock" in low or "frequência" in low or "frequencia" in low)
            and "mem" not in low
        )
    ):
        return "gpu_clock"

    # RAM do sistema (verificar antes de VRAM para não confundir "RAM usage" com "Memory usage")
    if "ram" in low and ("usage" in low or "uso" in low):
        return "ram_used"

    # VRAM da GPU (no Afterburner aparece como "Memory usage" / "Uso de memória")
    if (
        "vram" in low
        or "memory usage" in low
        or "uso de memória" in low
        or "uso de memoria" in low
        or "gpu memory" in low
    ) and "clock" not in low and "controller" not in low and "controlador" not in low:
        return "vram_used"

    # CPU
    if re.search(r"\bcpu\b", low) and ("usage" in low or "uso" in low) and not re.search(r"cpu\d+", low):
        return "cpu_usage"
    if re.search(r"\bcpu\b", low) and ("temp" in low or "temperatura" in low) and not re.search(r"cpu\d+", low):
        return "cpu_temp"

    return None


def _parse_afterburner_hml(content: str) -> dict:
    """Lê arquivos HardwareMonitoring.hml do MSI Afterburner."""
    reader = csv.reader(io.StringIO(content))
    col_map: dict[int, str] = {}
    unit_map: dict[int, str] = {}
    series: dict[str, list[float]] = {
        "fps": [],
        "frametime_ms": [],
        "gpu_usage": [],
        "gpu_temp": [],
        "gpu_clock": [],
        "vram_used": [],
        "cpu_usage": [],
        "cpu_temp": [],
        "ram_used": [],
    }
    raw_sample_rows = 0

    for row in reader:
        if not row:
            continue
        rec_type = row[0].strip()

        # Linha 02: nomes das colunas dos sensores
        if rec_type == "02":
            col_map.clear()
            unit_map.clear()
            for idx in range(2, len(row)):
                key = _classify_sensor(row[idx])
                if key and idx not in col_map:
                    col_map[idx] = key

        # Linha 03: uma linha por sensor -> row[2] = índice do sensor (0, 1, 2...), row[3] = unidade
        elif rec_type == "03" and len(row) >= 4:
            sensor_idx = _to_float(row[2])
            if sensor_idx is not None:
                unit_map[int(sensor_idx) + 2] = row[3].strip().lower()

        # Linha 80: amostras de telemetria
        elif rec_type == "80" and col_map:
            raw_sample_rows += 1
            # Ignora linhas fora de gameplay (Framerate N/A ou <= 1 FPS)
            fps_idx = next((i for i, k in col_map.items() if k == "fps"), None)
            if fps_idx is not None and fps_idx < len(row):
                fps_val = _to_float(row[fps_idx])
                if fps_val is None or fps_val <= 1.0:
                    continue

            for idx, key in col_map.items():
                if idx >= len(row):
                    continue
                val = _to_float(row[idx])
                if val is None:
                    continue
                # Ignora frametime zerado (0.000 ms) para não distorcer 1% Low / 0.1% Low
                if key == "frametime_ms" and val <= 0:
                    continue
                # Normaliza VRAM/RAM para MB caso o sensor esteja em GB
                if key in {"vram_used", "ram_used"} and unit_map.get(idx) == "gb":
                    val *= 1024.0
                series[key].append(val)

    if not col_map or raw_sample_rows == 0:
        raise ValueError("invalid_hml")

    fps_vals = series["fps"]
    ft_vals = series["frametime_ms"]

    # Se não houver FPS direto mas houver Frametime, deriva o FPS
    if not fps_vals and ft_vals:
        fps_vals = [1000.0 / ft for ft in ft_vals if ft > 0]

    avg_fps = round(sum(fps_vals) / len(fps_vals), 1) if fps_vals else None
    min_fps = round(min(fps_vals), 1) if fps_vals else None
    max_fps = round(max(fps_vals), 1) if fps_vals else None

    if ft_vals:
        p99_ft = _percentile(ft_vals, 99.0)
        p999_ft = _percentile(ft_vals, 99.9)
        fps_1_low = (
            round(1000.0 / p99_ft, 1)
            if p99_ft and p99_ft > 0
            else (round(_percentile(fps_vals, 1.0), 1) if fps_vals else None)
        )
        fps_01_low = (
            round(1000.0 / p999_ft, 1)
            if p999_ft and p999_ft > 0
            else (round(_percentile(fps_vals, 0.1), 1) if fps_vals else None)
        )
    else:
        fps_1_low = round(_percentile(fps_vals, 1.0), 1) if fps_vals else None
        fps_01_low = round(_percentile(fps_vals, 0.1), 1) if fps_vals else None

    avg_ft = round(sum(ft_vals) / len(ft_vals), 1) if ft_vals else None
    p99_ft = round(_percentile(ft_vals, 99.0), 1) if ft_vals else None
    stutter_count = (
        sum(1 for ft in ft_vals if avg_ft and ft > max(25.0, avg_ft * 2.5))
        if ft_vals
        else 0
    )

    gpu_u = series["gpu_usage"]
    gpu_t = series["gpu_temp"]
    gpu_c = series["gpu_clock"]
    vram = series["vram_used"]
    cpu_u = series["cpu_usage"]
    cpu_t = series["cpu_temp"]
    ram = series["ram_used"]

    # Clock médio da GPU quando sob carga (> 70% de uso) para detectar queda térmica
    loaded_clocks = [
        gpu_c[i] for i in range(min(len(gpu_c), len(gpu_u))) if gpu_u[i] >= 70.0
    ]

    return {
        "source": "MSI Afterburner (.hml)",
        "samples": len(fps_vals) or raw_sample_rows,
        "avg_fps": avg_fps,
        "min_fps": min_fps,
        "max_fps": max_fps,
        "fps_1_low": fps_1_low,
        "fps_01_low": fps_01_low,
        "avg_frametime_ms": avg_ft,
        "p99_frametime_ms": p99_ft,
        "stutter_count": stutter_count,
        "avg_gpu_usage": round(sum(gpu_u) / len(gpu_u), 1) if gpu_u else None,
        "avg_gpu_temp": round(sum(gpu_t) / len(gpu_t), 1) if gpu_t else None,
        "max_gpu_temp": round(max(gpu_t), 1) if gpu_t else None,
        "avg_gpu_clock": round(sum(loaded_clocks) / len(loaded_clocks)) if loaded_clocks else None,
        "min_gpu_clock_loaded": round(min(loaded_clocks)) if loaded_clocks else None,
        "avg_vram_mb": round(sum(vram) / len(vram)) if vram else None,
        "max_vram_mb": round(max(vram)) if vram else None,
        "avg_cpu_usage": round(sum(cpu_u) / len(cpu_u), 1) if cpu_u else None,
        "max_cpu_usage": round(max(cpu_u), 1) if cpu_u else None,
        "avg_cpu_temp": round(sum(cpu_t) / len(cpu_t), 1) if cpu_t else None,
        "max_cpu_temp": round(max(cpu_t), 1) if cpu_t else None,
        "avg_ram_mb": round(sum(ram) / len(ram)) if ram else None,
        "max_ram_mb": round(max(ram)) if ram else None,
    }


def _parse_rtss_benchmark(content: str) -> dict:
    """Lê arquivos Benchmark.txt gerados pelo RivaTuner Statistics Server (RTSS)."""
    def grab(pattern: str) -> float | None:
        m = re.search(pattern, content, re.IGNORECASE)
        return _to_float(m.group(1)) if m else None

    avg_fps = grab(r"(?:average|m[eé]dia)\s+framerate\s*:\s*([\d.,]+)")
    min_fps = grab(r"(?:minimum|m[ií]nima)\s+framerate\s*:\s*([\d.,]+)")
    max_fps = grab(r"(?:maximum|m[aá]xima)\s+framerate\s*:\s*([\d.,]+)")
    fps_1_low = grab(r"1%\s*low\s+framerate\s*:\s*([\d.,]+)")
    fps_01_low = grab(r"0\.1%\s*low\s+framerate\s*:\s*([\d.,]+)")

    if avg_fps is None and min_fps is None and fps_1_low is None:
        raise ValueError("invalid_rtss")

    return {
        "source": "RivaTuner Statistics Server (Benchmark.txt)",
        "samples": None,
        "avg_fps": avg_fps,
        "min_fps": min_fps,
        "max_fps": max_fps,
        "fps_1_low": fps_1_low,
        "fps_01_low": fps_01_low,
        "avg_frametime_ms": round(1000.0 / avg_fps, 1) if avg_fps and avg_fps > 0 else None,
        "p99_frametime_ms": round(1000.0 / fps_1_low, 1) if fps_1_low and fps_1_low > 0 else None,
        "stutter_count": None,
        "avg_gpu_usage": None,
        "avg_gpu_temp": None,
        "max_gpu_temp": None,
        "avg_gpu_clock": None,
        "min_gpu_clock_loaded": None,
        "avg_vram_mb": None,
        "max_vram_mb": None,
        "avg_cpu_usage": None,
        "max_cpu_usage": None,
        "avg_cpu_temp": None,
        "max_cpu_temp": None,
        "avg_ram_mb": None,
        "max_ram_mb": None,
    }


def analyze_telemetry_log(cur, req: AnalyzeLogRequest) -> dict:
    en = (getattr(req, "lang", "pt") or "pt").lower().startswith("en")
    fname = (req.filename or "").lower()
    content = req.content or ""

    if not content.strip():
        raise HTTPException(
            status_code=400,
            detail="The uploaded log file is empty." if en else "O arquivo enviado está vazio.",
        )

    # Tenta .hml primeiro se a extensão for .hml ou contiver registros "02," / "80,"
    metrics = None
    if fname.endswith(".hml") or re.search(r"(?m)^(?:02|80)\s*,", content):
        try:
            metrics = _parse_afterburner_hml(content)
        except ValueError:
            pass

    if metrics is None:
        try:
            metrics = _parse_rtss_benchmark(content)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Unrecognized log format. Upload a HardwareMonitoring.hml from MSI Afterburner or a Benchmark.txt from RTSS."
                    if en
                    else "Formato de arquivo não reconhecido. Envie o HardwareMonitoring.hml do MSI Afterburner ou o Benchmark.txt do RTSS."
                ),
            )

    # Busca dados físicos da GPU/CPU/Jogo no banco para cruzar com a telemetria real
    cur.execute("SELECT * FROM gpus WHERE id = %s", (req.gpu_id,))
    gpu = cur.fetchone()
    if not gpu:
        raise HTTPException(status_code=404, detail="GPU not found" if en else "GPU não encontrada")

    cpu = None
    if req.cpu_id:
        cur.execute("SELECT * FROM cpus WHERE id = %s", (req.cpu_id,))
        cpu = cur.fetchone()

    game = None
    if req.game_slug:
        cur.execute("SELECT * FROM games WHERE slug = %s", (req.game_slug,))
        game = cur.fetchone()

    findings: list[dict] = []
    avg_fps = metrics["avg_fps"]
    fps_1_low = metrics["fps_1_low"]
    avg_gpu = metrics["avg_gpu_usage"]
    avg_cpu = metrics["avg_cpu_usage"]
    max_vram_mb = metrics["max_vram_mb"]
    max_ram_mb = metrics["max_ram_mb"]
    max_gpu_temp = metrics["max_gpu_temp"]
    max_cpu_temp = metrics["max_cpu_temp"]

    gpu_vram_gb = float(gpu["vram_gb"] or 0)
    gpu_vram_mb = gpu_vram_gb * 1024.0 if gpu_vram_gb > 0 else 0.0
    total_ram_gb = req.total_ram_gb
    total_ram_mb = total_ram_gb * 1024.0

    # 1. Diagnóstico de Gargalo Principal (GPU vs CPU vs Memória)
    if avg_gpu is not None:
        if avg_gpu >= 92.0:
            findings.append({
                "status": "warning" if (avg_fps and avg_fps < 55) else "ok",
                "title": (
                    f"GPU Running at Full Capacity ({avg_gpu:.0f}% avg)"
                    if en
                    else f"Placa de Vídeo no Limite ({avg_gpu:.0f}% de uso médio)"
                ),
                "detail": (
                    f"Your {gpu['chipset']} is working near 100%, meaning graphics load is the main factor limiting framerate — your CPU and RAM are keeping up well."
                    if en
                    else f"Sua {gpu['chipset']} está trabalhando perto do máximo, indicando que a carga gráfica é o principal limite de FPS — seu processador e RAM estão acompanhando bem."
                ),
                "action": (
                    "To gain more FPS, lower resolution/render scale, turn on FSR/DLSS, or drop Shadow and Volumetric Lighting quality."
                    if en
                    else "Para ganhar mais FPS, reduza a resolução/escala de renderização, ative FSR/DLSS ou baixe Sombras e Iluminação Volumétrica."
                ),
            })
        elif avg_gpu < 82.0 and (avg_fps is None or avg_fps < 115):
            if not req.is_dual_channel:
                cause_en = (
                    f"Your {gpu['chipset']} averaged only {avg_gpu:.0f}% usage. Running RAM in Single Channel ({req.ram_sticks}x{req.ram_stick_gb}GB) is likely starving the system of memory bandwidth."
                )
                cause_pt = (
                    f"Sua {gpu['chipset']} ficou com média de apenas {avg_gpu:.0f}% de uso. Rodar a RAM em Single Channel ({req.ram_sticks}x{req.ram_stick_gb}GB) provavelmente está limitando a largura de banda e segurando os quadros."
                )
                act_en = "Adding a second matching RAM stick to enable Dual Channel usually unlocks higher GPU usage and smoother 1% lows."
                act_pt = "Adicionar um 2º pente igual para ativar Dual Channel costuma liberar mais uso da GPU e melhorar bastante os 1% lows."
            elif avg_cpu is not None and avg_cpu >= 70.0:
                cpu_name = cpu["name"] if cpu else "CPU"
                cause_en = (
                    f"Your {gpu['chipset']} averaged {avg_gpu:.0f}% usage while {cpu_name} reached {avg_cpu:.0f}% average load — indicating a CPU bottleneck."
                )
                cause_pt = (
                    f"Sua {gpu['chipset']} ficou em {avg_gpu:.0f}% de uso médio enquanto o {cpu_name} bateu {avg_cpu:.0f}% — sinal claro de gargalo de processador."
                )
                act_en = "Lower CPU-heavy options like Crowd/NPC Density, View Distance, and Physics, and close background apps."
                act_pt = "Reduza opções pesadas para o processador como Densidade de NPCs, Distância de Visão e Física, e feche programas em segundo plano."
            else:
                cpu_name = cpu["name"] if cpu else ("your CPU" if en else "seu processador")
                cause_en = (
                    f"Your {gpu['chipset']} averaged {avg_gpu:.0f}% usage. Either a single-thread CPU limit ({cpu_name}) or an FPS cap (V-Sync / frame limiter) is holding back full GPU utilization."
                )
                cause_pt = (
                    f"Sua {gpu['chipset']} ficou em {avg_gpu:.0f}% de uso médio. Isso geralmente ocorre por limite de desempenho por núcleo do processador ({cpu_name}) ou por trava de FPS (V-Sync / limitador do RTSS)."
                )
                act_en = "Check if V-Sync or an RTSS FPS limit is active; otherwise lower View Distance / Geometry settings."
                act_pt = "Verifique se o V-Sync ou limitador de FPS do RTSS está ativo; caso não esteja, reduza Distância de Visão e Geometria."

            findings.append({
                "status": "warning",
                "title": (
                    f"GPU Underutilized ({avg_gpu:.0f}% avg) — CPU or Memory Limit"
                    if en
                    else f"GPU Subutilizada ({avg_gpu:.0f}% de uso) — Limite de CPU ou Memória"
                ),
                "detail": cause_en if en else cause_pt,
                "action": act_en if en else act_pt,
            })

    is_integrated = bool(gpu.get("is_integrated"))

    # 2. VRAM (Dedicada vs. Compartilhada/Alocada em iGPU)
    if max_vram_mb is not None:
        used_gb = max_vram_mb / 1024.0
        if is_integrated:
            if not req.is_dual_channel:
                findings.append({
                    "status": "warning",
                    "title": (
                        f"Shared VRAM Allocated ({used_gb:.1f}GB from System RAM · Single Channel)"
                        if en
                        else f"VRAM Alocada da RAM ({used_gb:.1f}GB · Single Channel)"
                    ),
                    "detail": (
                        f"Your {gpu['chipset']} allocates video memory directly from system RAM. Running in Single Channel cuts that memory bandwidth in half, limiting framerate."
                        if en
                        else f"Sua {gpu['chipset']} aloca memória de vídeo direto da RAM do sistema. Em Single Channel, a largura de banda cai pela metade e segura o FPS."
                    ),
                    "action": (
                        "Adding a second matching RAM stick enables Dual Channel and directly boosts integrated GPU performance."
                        if en
                        else "Adicionar um 2º pente igual ativa Dual Channel e dá ganho direto de desempenho no vídeo integrado."
                    ),
                })
            else:
                findings.append({
                    "status": "ok",
                    "title": (
                        f"Shared VRAM Allocated ({used_gb:.1f}GB from {total_ram_gb}GB RAM)"
                        if en
                        else f"VRAM Alocada da RAM ({used_gb:.1f}GB de {total_ram_gb}GB RAM)"
                    ),
                    "detail": (
                        f"Your {gpu['chipset']} dynamically allocates video memory from system RAM. With {total_ram_gb}GB in Dual Channel, memory bandwidth is well-suited for integrated graphics."
                        if en
                        else f"Sua {gpu['chipset']} aloca memória de vídeo dinamicamente da RAM do sistema. Com {total_ram_gb}GB em Dual Channel, a largura de banda está bem aproveitada."
                    ),
                    "action": None,
                })
        elif gpu_vram_mb > 0:
            vram_pct = (max_vram_mb / gpu_vram_mb) * 100.0
            if vram_pct >= 90.0 or (gpu_vram_mb - max_vram_mb) <= 450:
                findings.append({
                    "status": "error",
                    "title": (
                        f"Dedicated VRAM Near Limit ({used_gb:.1f}GB / {gpu_vram_gb:.0f}GB)"
                        if en
                        else f"VRAM Dedicada no Limite ({used_gb:.1f}GB / {gpu_vram_gb:.0f}GB)"
                    ),
                    "detail": (
                        f"Peak video memory hit {vram_pct:.0f}% of your {gpu['chipset']}'s dedicated buffer. When VRAM overflows into system RAM, games suffer heavy stuttering."
                        if en
                        else f"O pico atingiu {vram_pct:.0f}% da memória dedicada da sua {gpu['chipset']}. Quando a VRAM estoura para a RAM do PC, ocorrem engasgos bruscos ao virar a câmera."
                    ),
                    "action": (
                        "Lower Texture Quality by one notch and disable Ray Tracing or high-res texture packs."
                        if en
                        else "Reduza a Qualidade das Texturas em um nível e desative Ray Tracing ou pacotes de texturas ultra."
                    ),
                })
            else:
                findings.append({
                    "status": "ok",
                    "title": (
                        f"Healthy Dedicated VRAM ({used_gb:.1f}GB / {gpu_vram_gb:.0f}GB)"
                        if en
                        else f"VRAM Dedicada com Folga ({used_gb:.1f}GB / {gpu_vram_gb:.0f}GB)"
                    ),
                    "detail": (
                        "Video memory stayed well within your GPU's dedicated buffer without spilling into system RAM."
                        if en
                        else "A memória de vídeo ficou dentro do limite físico dedicado da placa, sem transbordar para a RAM."
                    ),
                    "action": None,
                })

    # 3. Saturação de RAM do Sistema (cruzado com total_ram_gb do usuário)
    if max_ram_mb is not None and total_ram_mb > 0:
        ram_pct = (max_ram_mb / total_ram_mb) * 100.0
        used_ram_gb = max_ram_mb / 1024.0
        if ram_pct >= 88.0 or (total_ram_mb - max_ram_mb) <= 1400:
            findings.append({
                "status": "error",
                "title": (
                    f"System RAM Saturated ({used_ram_gb:.1f}GB / {total_ram_gb}GB)"
                    if en
                    else f"Memória RAM Saturada ({used_ram_gb:.1f}GB / {total_ram_gb}GB)"
                ),
                "detail": (
                    "Memory usage peaked near total capacity, forcing Windows to swap data to disk (pagefile) and causing micro-freezes."
                    if en
                    else "O uso de RAM chegou perto do limite total, obrigando o Windows a usar paginação em disco e gerando micro-travamentos."
                ),
                "action": (
                    "Close browsers/launchers before playing; upgrading to 16GB–32GB Dual Channel will give lasting relief."
                    if en
                    else "Feche navegadores e programas pesados antes de jogar; expandir para 16GB–32GB em Dual Channel resolve de vez."
                ),
            })

    # 4. Temperatura e Thermal Throttling
    gpu_temp_limit = 83.0 if req.is_laptop else 86.0
    cpu_temp_limit = 93.0 if req.is_laptop else 88.0
    thermal_issues = []

    if max_gpu_temp is not None and max_gpu_temp >= gpu_temp_limit:
        thermal_issues.append(
            f"GPU reached {max_gpu_temp:.0f}°C" if en else f"GPU atingiu {max_gpu_temp:.0f}°C"
        )
    if max_cpu_temp is not None and max_cpu_temp >= cpu_temp_limit:
        thermal_issues.append(
            f"CPU reached {max_cpu_temp:.0f}°C" if en else f"CPU atingiu {max_cpu_temp:.0f}°C"
        )

    if thermal_issues:
        joined = " and ".join(thermal_issues) if en else " e ".join(thermal_issues)
        if req.is_laptop:
            thermal_action = (
                "Recommended maintenance & cooling steps for laptops:"
                if en
                else "Passos recomendados de limpeza e resfriamento para notebook:"
            )
            thermal_tips = (
                [
                    "Elevate the rear of the laptop (or use a cooling pad) and avoid playing on beds, couches, or fabrics that block bottom air intakes.",
                    "Clean dust from fans and exhaust vents every 6–12 months; if the laptop is 1.5–2+ years old without service, replacing dried thermal paste makes a major difference.",
                    "Quick workaround: in Windows Power Plan → Processor Power Management, set Maximum Processor State to 99% to tame aggressive Turbo Boost spikes (-10 to 15°C).",
                ]
                if en
                else [
                    "Eleve a traseira do notebook (ou use base refrigerada) e evite jogar sobre cama, sofá ou tecido, que tampam as entradas de ar inferiores.",
                    "Limpe a poeira das ventoinhas e das saídas de ar a cada 6–12 meses; se já passou de 1,5–2 anos sem manutenção, a troca da pasta térmica ressecada derruba bastante a temperatura.",
                    "Alívio rápido: no Plano de Energia do Windows → Gerenciamento de energia do processador, reduza o Estado de desempenho máximo de 100% para 99% para segurar picos de Turbo Boost (-10 a 15°C).",
                ]
            )
        else:
            thermal_action = (
                "Recommended maintenance & airflow steps for desktops:"
                if en
                else "Passos recomendados de limpeza e fluxo de ar para desktop:"
            )
            thermal_tips = (
                [
                    "Clean front/bottom dust filters, the CPU heatsink, and GPU fans (hold fan blades still if using compressed air).",
                    "Verify balanced case airflow (intake at the front, exhaust at the rear/top) and set a more aggressive custom fan curve in MSI Afterburner.",
                    "If it has been over 2 years since the last maintenance, consider reapplying fresh thermal paste on the CPU/GPU.",
                ]
                if en
                else [
                    "Limpe filtros de poeira frontais/inferiores, o dissipador da CPU e as ventoinhas da GPU (segure as pás ao usar ar comprimido).",
                    "Confira se o fluxo de ar do gabinete está equilibrado (ar entrando pela frente e saindo por trás/cima) e ajuste uma curva de ventoinhas mais ativa no MSI Afterburner.",
                    "Se a última manutenção passou de 2 anos, avalie reaplicar pasta térmica nova no processador/placa de vídeo.",
                ]
            )

        findings.append({
            "status": "error",
            "title": (
                f"High Temperatures Detected ({joined})"
                if en
                else f"Temperatura Elevada ({joined})"
            ),
            "detail": (
                "Operating near thermal limits triggers automatic clock throttling, causing sudden FPS drops and stuttering mid-session even when your hardware specs are strong enough."
                if en
                else "Operar perto do limite térmico ativa a redução automática de clock (thermal throttling), derrubando o FPS e causando engasgos no meio da partida."
            ),
            "action": thermal_action,
            "tips": thermal_tips,
        })
    elif max_gpu_temp is not None or max_cpu_temp is not None:
        parts = []
        if max_gpu_temp is not None:
            parts.append(f"GPU max {max_gpu_temp:.0f}°C" if en else f"GPU máx. {max_gpu_temp:.0f}°C")
        if max_cpu_temp is not None:
            parts.append(f"CPU max {max_cpu_temp:.0f}°C" if en else f"CPU máx. {max_cpu_temp:.0f}°C")
        findings.append({
            "status": "ok",
            "title": (
                f"Temperatures Under Control ({' · '.join(parts)})"
                if en
                else f"Temperaturas Sob Controle ({' · '.join(parts)})"
            ),
            "detail": (
                "No signs of thermal throttling during the recorded session."
                if en
                else "Nenhum sinal de perda de desempenho por superaquecimento durante a sessão gravada."
            ),
            "action": None,
        })

    # 5. Estabilidade de Frametime / 1% Low (funciona tanto no .hml quanto no Benchmark.txt do RTSS)
    if avg_fps and fps_1_low:
        low_ratio = fps_1_low / max(avg_fps, 1.0)
        stutters = metrics["stutter_count"] or 0
        if low_ratio < 0.55 or stutters >= 6:
            hdd_hint_en = " Running on an HDD also contributes to asset-streaming hitches." if not req.has_ssd else ""
            hdd_hint_pt = " Rodar em HD mecânico também contribui para engasgos ao carregar cenários." if not req.has_ssd else ""
            findings.append({
                "status": "warning",
                "title": (
                    f"Frametime Stuttering Detected (1% Low: {fps_1_low:.0f} FPS vs. {avg_fps:.0f} avg)"
                    if en
                    else f"Instabilidade / Engasgos Detectados (1% Low: {fps_1_low:.0f} FPS vs. {avg_fps:.0f} médio)"
                ),
                "detail": (
                    f"Even though average framerate is {avg_fps:.0f} FPS, sharp drops to {fps_1_low:.0f} FPS hurt smoothness.{hdd_hint_en}"
                    if en
                    else f"Mesmo com média de {avg_fps:.0f} FPS, quedas bruscas até {fps_1_low:.0f} FPS prejudicam a fluidez.{hdd_hint_pt}"
                ),
                "action": (
                    "Cap FPS slightly below your average (via RTSS) for a flat frametime line, and ensure the game is installed on an SSD."
                    if en
                    else "Trave o FPS um pouco abaixo da média (pelo RTSS) para estabilizar a linha de frametime e mantenha o jogo instalado em SSD."
                ),
            })
        else:
            findings.append({
                "status": "ok",
                "title": (
                    f"Consistent Frametime Pacing (1% Low: {fps_1_low:.0f} FPS)"
                    if en
                    else f"Frametime Estável (1% Low: {fps_1_low:.0f} FPS)"
                ),
                "detail": (
                    "Minimums stayed close to your average framerate, delivering smooth frame pacing."
                    if en
                    else "Os mínimos ficaram próximos da média de FPS, garantindo fluidez sem engasgos perceptíveis."
                ),
                "action": None,
            })

    # Veredito geral da sessão real
    if avg_fps is not None:
        if avg_fps >= 55 and (fps_1_low is None or fps_1_low >= 38):
            verdict = "SMOOTH REAL-WORLD SESSION" if en else "DESEMPENHO REAL FLUIDO"
            verdict_level = "great"
        elif avg_fps >= 30:
            verdict = "PLAYABLE — ROOM TO OPTIMIZE" if en else "JOGÁVEL — COM MARGEM PARA AJUSTE"
            verdict_level = "playable"
        else:
            verdict = "HEAVY BOTTLENECK DETECTED" if en else "GARGALO SEVERO DETECTADO"
            verdict_level = "low"
    else:
        verdict = "SESSION ANALYZED" if en else "SESSÃO ANALISADA"
        verdict_level = "playable"

    # Se uploaded RTSS Benchmark.txt (sem sensores de GPU/temp), orienta como obter o diagnóstico completo
    if avg_gpu is None and max_vram_mb is None and max_gpu_temp is None:
        findings.append({
            "status": "warning",
            "title": (
                "FPS-Only Summary (RTSS Benchmark.txt)"
                if en
                else "Resumo Apenas de FPS (Benchmark.txt do RTSS)"
            ),
            "detail": (
                "This file records framerate and 1% lows, but does not include GPU/CPU usage, VRAM, or temperatures."
                if en
                else "Esse arquivo registra FPS e 1% low, mas não inclui uso de GPU/CPU, VRAM nem temperaturas."
            ),
            "action": (
                "For full hardware bottleneck & temperature diagnosis, enable 'Log history to file' in MSI Afterburner (Settings → Monitoring) and upload HardwareMonitoring.hml."
                if en
                else "Para diagnóstico completo de uso de peças, VRAM e temperatura, ative 'Salvar histórico em arquivo' no MSI Afterburner (Configurações → Monitoramento) e envie o HardwareMonitoring.hml."
            ),
        })

    return {
        "verdict": verdict,
        "verdict_level": verdict_level,
        "game": game["title"] if game else None,
        "gpu_name": gpu["chipset"],
        "is_integrated": is_integrated,
        "cpu_name": cpu["name"] if cpu else None,
        "metrics": metrics,
        "findings": findings,
    }
