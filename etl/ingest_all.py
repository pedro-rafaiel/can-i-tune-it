import json
import re
from pathlib import Path
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values

DB_CONFIG = {
    "host": "localhost",
    "port": 5432,
    "dbname": "hardware_specs",
    "user": "admin",
    "password": "admin_password",
}

ROOT_DIR = Path(__file__).resolve().parent.parent
PARTS_DIR = ROOT_DIR / "raw" / "pc-parts"
BENCH_DIR = ROOT_DIR / "raw" / "benchmarks"


def normalize(text: str) -> str:
    if not isinstance(text, str):
        return ""
    s = text.lower()
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"@\s*[\d.]+\s*ghz", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def load_json(filename: str):
    path = PARTS_DIR / filename
    if not path.exists():
        print(f"[AVISO] Ficheiro não encontrado: {path}")
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_csv(filename: str):
    path = BENCH_DIR / filename
    if not path.exists():
        print(f"[AVISO] CSV não encontrado: {path}")
        return pd.DataFrame()
    return pd.read_csv(path)


def to_int(val):
    try:
        return int(float(val)) if pd.notna(val) else None
    except (ValueError, TypeError):
        return None


def to_float(val):
    try:
        return float(val) if pd.notna(val) else None
    except (ValueError, TypeError):
        return None


def ingest_gpus(cur):
    gpus_json = load_json("video-card.json")
    df_bench = load_csv("GPU_benchmarks_v7.csv")
    df_apis = load_csv("GPU_scores_graphicsAPIs.csv")
    df_specs = load_csv("gpu_specs_v7.csv")

    # Mapas de benchmarks
    bench_map = {}
    max_g3d = 30000.0
    if not df_bench.empty:
        max_g3d = float(df_bench["G3Dmark"].max())
        for _, r in df_bench.iterrows():
            k = normalize(r.get("gpuName", ""))
            if k and k not in bench_map:
                bench_map[k] = r

    vulkan_map = {}
    if not df_apis.empty:
        for _, r in df_apis.iterrows():
            k = normalize(r.get("Device", ""))
            v = to_int(r.get("Vulkan"))
            if k and v and k not in vulkan_map:
                vulkan_map[k] = v

    igp_set = set()
    specs_vram = {}
    if not df_specs.empty:
        # Filtra especulações inválidas de 2025
        df_specs = df_specs[df_specs["releaseYear"].fillna(0) <= 2024]
        for _, r in df_specs.iterrows():
            k = normalize(r.get("productName", ""))
            if not k:
                continue
            if str(r.get("igp", "")).strip().lower() == "yes":
                igp_set.add(k)
            if pd.notna(r.get("memSize")):
                specs_vram[k] = to_float(r.get("memSize"))

    records = {}

    # 1. GPUs do PCPartPicker (Desktop moderno até RTX 50 / RX 9000)
    for item in gpus_json:
        chipset = (item.get("chipset") or "").strip()
        if not chipset:
            continue
        vram = to_float(item.get("memory"))
        has_gb = bool(re.search(r"\b\d+\s*gb\b", chipset, re.IGNORECASE))
        if vram and not has_gb:
            vram_str = f"{int(vram)}GB" if vram.is_integer() else f"{vram}GB"
            full_name = f"{chipset} {vram_str}"
        else:
            full_name = chipset

        norm_full = normalize(full_name)
        norm_base = normalize(chipset)
        if norm_full in records:
            continue

        b = bench_map.get(norm_full)
        if b is None:
            b = bench_map.get(norm_base)

        g3d = to_int(b["G3Dmark"]) if b is not None else None
        tdp = to_int(b["TDP"]) if b is not None else None
        score = min(100, max(1, round((g3d / max_g3d) * 100))) if g3d else None
        vk = vulkan_map.get(norm_full) or vulkan_map.get(norm_base)

        mfg = "NVIDIA" if "geforce" in norm_base or "rtx" in norm_base or "quadro" in norm_base else (
            "AMD" if "radeon" in norm_base or "firepro" in norm_base else (
                "Intel" if "arc" in norm_base or "iris" in norm_base or "uhd" in norm_base else None
            )
        )
        is_laptop = any(w in norm_full for w in ["laptop", "mobile", "max q"])
        is_igp = (norm_base in igp_set) or any(w in norm_full for w in ["iris", "uhd", "vega", "radeon graphics"])

        records[norm_full] = (
            full_name[:180], norm_full[:180], mfg, vram, to_int(item.get("boost_clock")),
            tdp, g3d, vk, score, is_laptop, is_igp, "pcpartpicker"
        )

    # 2. GPUs de portáteis e integradas vindas dos CSVs (ex: Iris Xe, RTX Mobile, Steam Deck)
    for k, r in bench_map.items():
        if k in records:
            continue
        name = str(r.get("gpuName", "")).strip()
        cat = str(r.get("category", "")).lower()
        is_laptop = ("mobile" in cat) or any(w in k for w in ["laptop", "mobile", "max q"])
        is_igp = (k in igp_set) or any(w in k for w in ["iris", "uhd", "hd graphics", "vega", "radeon graphics"])
        g3d = to_int(r.get("G3Dmark"))
        score = min(100, max(1, round((g3d / max_g3d) * 100))) if g3d else None
        mfg = "NVIDIA" if any(w in k for w in ["geforce", "rtx", "gtx", "quadro"]) else (
            "AMD" if any(w in k for w in ["radeon", "rx ", "vega", "firepro"]) else (
                "Intel" if any(w in k for w in ["intel", "iris", "uhd", "arc"]) else None
            )
        )
        records[k] = (
            name[:180], k[:180], mfg, specs_vram.get(k), None,
            to_int(r.get("TDP")), g3d, vulkan_map.get(k), score, is_laptop, is_igp, "kaggle_bench"
        )

    execute_values(
        cur,
        """
        INSERT INTO gpus (
            chipset, normalized_name, manufacturer, vram_gb, boost_clock_mhz,
            tdp_w, g3d_mark, vulkan_score, benchmark_score, is_laptop, is_integrated, source
        ) VALUES %s
        ON CONFLICT (normalized_name) DO UPDATE SET
            g3d_mark = COALESCE(EXCLUDED.g3d_mark, gpus.g3d_mark),
            vulkan_score = COALESCE(EXCLUDED.vulkan_score, gpus.vulkan_score),
            benchmark_score = COALESCE(EXCLUDED.benchmark_score, gpus.benchmark_score)
        """,
        list(records.values()),
    )
    print(f"[OK] GPUs totais (Desktop + Portáteis + Integradas): {len(records)}")


def ingest_cpus(cur):
    cpus_json = load_json("cpu.json")
    df_bench = load_csv("CPU_benchmark_v4.csv")

    bench_map = {}
    max_mark = 60000.0
    if not df_bench.empty:
        # Usa percentil 98 (desktop topo de gama) para não esmagar os scores com servidores EPYC/Threadripper
        desktop_df = df_bench[df_bench["category"].isin(["Desktop", "Laptop"])]
        if not desktop_df.empty:
            max_mark = float(desktop_df["cpuMark"].quantile(0.99))
        for _, r in df_bench.iterrows():
            k = normalize(r.get("cpuName", ""))
            if k and k not in bench_map:
                bench_map[k] = r

    records = {}

    # 1. CPUs do PCPartPicker
    for item in cpus_json:
        name = (item.get("name") or "").strip()
        if not name:
            continue
        k = normalize(name)
        if k in records:
            continue

        b = bench_map.get(k)
        c_mark = to_int(b["cpuMark"]) if b is not None else None
        t_mark = to_int(b["threadMark"]) if b is not None else None
        socket = str(b["socket"]).strip() if (b is not None and pd.notna(b.get("socket"))) else None
        score = min(100, max(1, round((c_mark / max_mark) * 100))) if c_mark else None
        is_laptop = bool(re.search(r"\b\d{4,5}[uhm]\b|hx\b", k))

        records[k] = (
            name[:180], k[:180], to_int(item.get("core_count")),
            to_float(item.get("core_clock")), to_float(item.get("boost_clock")),
            item.get("microarchitecture"), to_int(item.get("tdp")),
            item.get("graphics"), socket, c_mark, t_mark, score, is_laptop, "pcpartpicker"
        )

    # 2. CPUs de portáteis e modelos extra do CSV de benchmarks
    for k, r in bench_map.items():
        if k in records:
            continue
        cat = str(r.get("category", "")).lower()
        if "server" in cat:
            continue  # mantém a base focada em PCs/portáteis de consumo
        name = str(r.get("cpuName", "")).strip()
        c_mark = to_int(r.get("cpuMark"))
        t_mark = to_int(r.get("threadMark"))
        score = min(100, max(1, round((c_mark / max_mark) * 100))) if c_mark else None
        is_laptop = ("laptop" in cat) or ("mobile" in cat)
        socket = str(r.get("socket")).strip() if pd.notna(r.get("socket")) else None

        records[k] = (
            name[:180], k[:180], to_int(r.get("cores")),
            None, None, None, to_int(r.get("TDP")),
            None, socket, c_mark, t_mark, score, is_laptop, "kaggle_bench"
        )

    execute_values(
        cur,
        """
        INSERT INTO cpus (
            name, normalized_name, core_count, core_clock_ghz, boost_clock_ghz,
            microarchitecture, tdp_w, integrated_graphics, socket,
            cpu_mark, thread_mark, benchmark_score, is_laptop, source
        ) VALUES %s
        ON CONFLICT (normalized_name) DO UPDATE SET
            cpu_mark = COALESCE(EXCLUDED.cpu_mark, cpus.cpu_mark),
            thread_mark = COALESCE(EXCLUDED.thread_mark, cpus.thread_mark),
            socket = COALESCE(EXCLUDED.socket, cpus.socket),
            benchmark_score = COALESCE(EXCLUDED.benchmark_score, cpus.benchmark_score)
        """,
        list(records.values()),
    )
    print(f"[OK] CPUs totais (Desktop + Portáteis): {len(records)}")


def ingest_ram(cur):
    data = load_json("memory.json")
    rows = []
    for item in data:
        speed = item.get("speed")
        modules = item.get("modules")
        if not (isinstance(speed, list) and len(speed) == 2):
            continue
        if not (isinstance(modules, list) and len(modules) == 2):
            continue

        ddr_gen, mhz = speed[0], speed[1]
        if ddr_gen not in (2, 3, 4, 5):
            continue

        mod_count, mod_gb = modules[0], modules[1]
        name = (item.get("name") or "").strip()
        low = name.lower()
        is_sodimm = any(w in low for w in ["so-dimm", "sodimm", "impact"]) or bool(re.search(r"s5\b", low))

        rows.append((
            name[:250], f"DDR{ddr_gen}", to_int(mhz), to_int(mod_count),
            to_int(mod_gb), to_int(mod_count * mod_gb), to_int(item.get("cas_latency")),
            "SO-DIMM" if is_sodimm else "DIMM", to_float(item.get("price"))
        ))

    cur.execute("TRUNCATE TABLE ram_kits RESTART IDENTITY;")
    execute_values(
        cur,
        """
        INSERT INTO ram_kits (
            name, ram_type, speed_mhz, modules_count, module_gb,
            total_gb, cas_latency, form_factor, price_usd
        ) VALUES %s
        """,
        rows,
    )
    print(f"[OK] Kits de RAM (DDR2–DDR5) inseridos: {len(rows)}")


def ingest_motherboards(cur):
    data = load_json("motherboard.json")
    rows = [
        (
            (item.get("name") or "")[:220],
            item.get("socket"),
            item.get("form_factor"),
            to_int(item.get("max_memory")),
            to_int(item.get("memory_slots")),
            to_float(item.get("price")),
        )
        for item in data if item.get("name")
    ]
    cur.execute("TRUNCATE TABLE motherboards RESTART IDENTITY;")
    execute_values(
        cur,
        """
        INSERT INTO motherboards (name, socket, form_factor, max_memory_gb, memory_slots, price_usd)
        VALUES %s
        """,
        rows,
    )
    print(f"[OK] Placas-mãe inseridas: {len(rows)}")


def ingest_storage(cur):
    data = load_json("internal-hard-drive.json")
    rows = []
    for item in data:
        name = (item.get("name") or "").strip()
        if not name:
            continue
        raw_type = item.get("type")
        if str(raw_type).upper() == "SSD":
            d_type, rpm = "SSD", None
        else:
            d_type, rpm = "HDD", to_int(raw_type)

        rows.append((
            name[:220], to_int(item.get("capacity")), d_type, rpm,
            str(item.get("form_factor")) if item.get("form_factor") is not None else None,
            item.get("interface"), to_float(item.get("price"))
        ))

    cur.execute("TRUNCATE TABLE storage_drives RESTART IDENTITY;")
    execute_values(
        cur,
        """
        INSERT INTO storage_drives (name, capacity_gb, drive_type, rpm, form_factor, interface, price_usd)
        VALUES %s
        """,
        rows,
    )
    print(f"[OK] Discos (SSD/HDD) inseridos: {len(rows)}")


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cur:
            ingest_gpus(cur)
            ingest_cpus(cur)
            ingest_ram(cur)
            ingest_motherboards(cur)
            ingest_storage(cur)
        conn.commit()
        print("Pipeline completo concluído com sucesso.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
