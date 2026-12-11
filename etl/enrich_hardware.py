import argparse
import csv
import io
import json
import re
import urllib.request
from pathlib import Path
from web.db import get_conn

# URLs raw opcionais (se algum repo mudar caminho/branch, o script segue normalmente com o pacote local)
DEFAULT_CPU_CSV_URLS = [
    "https://raw.githubusercontent.com/felixsteinke/cpu-spec-dataset/main/dataset/intel-cpus.csv",
    "https://raw.githubusercontent.com/felixsteinke/cpu-spec-dataset/main/dataset/amd-cpus.csv",
]
DEFAULT_GPU_JSON_URLS = [
    "https://raw.githubusercontent.com/RightNow-AI/RightNow-GPU-Database/main/gpus.json",
]

LAPTOP_CPU_RE = re.compile(
    r"(\b\d{4,5}(u|p|h|hx|hs|hk|g[147]|y|v)\b|\bmobile\b|\blaptop\b|\bcore\s+ultra\s+\d\s+\d{3}[uhv]\b)",
    re.IGNORECASE,
)
LAPTOP_GPU_RE = re.compile(r"\b(laptop|mobile|max-q|m\b)\b", re.IGNORECASE)
INTEGRATED_GPU_RE = re.compile(
    r"\b(iris\s*xe|uhd\s*graphics|hd\s*graphics|vega\s*\d+|radeon\s*(660m|680m|740m|760m|780m|880m|890m)|arc\s*graphics|integrated)\b",
    re.IGNORECASE,
)

# Pacote calibrado (escala 0-100) cobrindo lacunas comuns de datasets desktop: CPUs mobile e GPUs/iGPUs recentes
CURATED_CPUS = [
    # (name, core_count, boost_clock_ghz, benchmark_score, is_laptop)
    # Intel 12ª / 13ª / 14ª Gen Mobile
    ("Intel Core i5-1235U", 10, 4.4, 52, True),
    ("Intel Core i5-12450H", 8, 4.4, 58, True),
    ("Intel Core i5-12500H", 12, 4.5, 65, True),
    ("Intel Core i7-1255U", 10, 4.7, 56, True),
    ("Intel Core i7-12650H", 10, 4.7, 68, True),
    ("Intel Core i7-12700H", 14, 4.7, 74, True),
    ("Intel Core i5-1335U", 10, 4.6, 56, True),
    ("Intel Core i5-13420H", 8, 4.6, 62, True),
    ("Intel Core i5-13500H", 12, 4.7, 68, True),
    ("Intel Core i7-1355U", 10, 5.0, 62, True),
    ("Intel Core i7-13620H", 10, 4.9, 72, True),
    ("Intel Core i7-13700H", 14, 5.0, 78, True),
    ("Intel Core i7-13700HX", 16, 5.0, 84, True),
    ("Intel Core i9-13900H", 14, 5.4, 82, True),
    ("Intel Core i9-13900HX", 24, 5.4, 92, True),
    ("Intel Core i7-14650HX", 16, 5.2, 86, True),
    ("Intel Core i7-14700HX", 20, 5.5, 90, True),
    ("Intel Core i9-14900HX", 24, 5.8, 96, True),
    # Intel Core Ultra (Meteor Lake / Lunar Lake / Arrow Lake)
    ("Intel Core Ultra 5 125H", 14, 4.5, 68, True),
    ("Intel Core Ultra 7 155H", 16, 4.8, 76, True),
    ("Intel Core Ultra 9 185H", 16, 5.1, 82, True),
    ("Intel Core Ultra 7 258V", 8, 4.8, 72, True),
    ("Intel Core Ultra 7 265K", 20, 5.5, 94, False),
    ("Intel Core Ultra 9 285K", 24, 5.7, 99, False),
    # AMD Ryzen Mobile & Desktop recentes
    ("AMD Ryzen 5 5500U", 6, 4.0, 46, True),
    ("AMD Ryzen 5 5600H", 6, 4.2, 56, True),
    ("AMD Ryzen 7 5700U", 8, 4.3, 52, True),
    ("AMD Ryzen 7 5800H", 8, 4.4, 64, True),
    ("AMD Ryzen 5 7520U", 4, 4.3, 38, True),
    ("AMD Ryzen 5 7535HS", 6, 4.5, 60, True),
    ("AMD Ryzen 5 7640HS", 6, 5.0, 68, True),
    ("AMD Ryzen 7 7735HS", 8, 4.7, 70, True),
    ("AMD Ryzen 7 7840HS", 8, 5.1, 78, True),
    ("AMD Ryzen 7 8845HS", 8, 5.1, 80, True),
    ("AMD Ryzen 9 7945HX", 16, 5.4, 94, True),
    ("AMD Ryzen AI 9 HX 370", 12, 5.1, 86, True),
    ("AMD Ryzen 7 5700X3D", 8, 4.1, 78, False),
    ("AMD Ryzen 7 7800X3D", 8, 5.0, 95, False),
    ("AMD Ryzen 7 9800X3D", 8, 5.2, 100, False),
    ("AMD Ryzen 5 9600X", 6, 5.4, 82, False),
    ("AMD Ryzen 7 9700X", 8, 5.5, 88, False),
]

CURATED_GPUS = [
    # (chipset, manufacturer, vram_gb, benchmark_score, is_laptop, is_integrated)
    # iGPUs modernas
    ("Intel Iris Xe", "Intel", 0, 12, True, True),
    ("Intel Arc Graphics (Meteor Lake)", "Intel", 0, 20, True, True),
    ("Intel Arc 140V", "Intel", 0, 24, True, True),
    ("AMD Radeon 680M", "AMD", 0, 18, True, True),
    ("AMD Radeon 780M", "AMD", 0, 24, True, True),
    ("AMD Radeon 890M", "AMD", 0, 28, True, True),
    # NVIDIA RTX 40 / 50 Laptop
    ("GeForce RTX 3050 Laptop", "NVIDIA", 4, 34, True, False),
    ("GeForce RTX 3050 6GB Laptop", "NVIDIA", 6, 38, True, False),
    ("GeForce RTX 4050 Laptop", "NVIDIA", 6, 48, True, False),
    ("GeForce RTX 4060 Laptop", "NVIDIA", 8, 58, True, False),
    ("GeForce RTX 4070 Laptop", "NVIDIA", 8, 68, True, False),
    ("GeForce RTX 4080 Laptop", "NVIDIA", 12, 82, True, False),
    ("GeForce RTX 4090 Laptop", "NVIDIA", 16, 90, True, False),
    ("GeForce RTX 5060 Laptop", "NVIDIA", 8, 66, True, False),
    ("GeForce RTX 5070 Laptop", "NVIDIA", 8, 76, True, False),
    ("GeForce RTX 5080 Laptop", "NVIDIA", 16, 90, True, False),
    ("GeForce RTX 5090 Laptop", "NVIDIA", 24, 96, True, False),
    # NVIDIA RTX 40 / 50 Desktop
    ("GeForce RTX 4060 8GB", "NVIDIA", 8, 60, False, False),
    ("GeForce RTX 4060 Ti 8GB", "NVIDIA", 8, 68, False, False),
    ("GeForce RTX 4060 Ti 16GB", "NVIDIA", 16, 70, False, False),
    ("GeForce RTX 4070 Super", "NVIDIA", 12, 82, False, False),
    ("GeForce RTX 4070 Ti Super", "NVIDIA", 16, 88, False, False),
    ("GeForce RTX 4080 Super", "NVIDIA", 16, 94, False, False),
    ("GeForce RTX 5060 8GB", "NVIDIA", 8, 68, False, False),
    ("GeForce RTX 5060 Ti 16GB", "NVIDIA", 16, 76, False, False),
    ("GeForce RTX 5070 12GB", "NVIDIA", 12, 85, False, False),
    ("GeForce RTX 5070 Ti 16GB", "NVIDIA", 16, 92, False, False),
    ("GeForce RTX 5080 16GB", "NVIDIA", 16, 96, False, False),
    ("GeForce RTX 5090 32GB", "NVIDIA", 32, 100, False, False),
    # AMD RX 7000 / 9000 & Intel Arc Desktop
    ("Radeon RX 7600 8GB", "AMD", 8, 58, False, False),
    ("Radeon RX 7600 XT 16GB", "AMD", 16, 62, False, False),
    ("Radeon RX 7700 XT 12GB", "AMD", 12, 74, False, False),
    ("Radeon RX 7800 XT 16GB", "AMD", 16, 80, False, False),
    ("Radeon RX 7900 GRE 16GB", "AMD", 16, 84, False, False),
    ("Radeon RX 9060 XT 16GB", "AMD", 16, 72, False, False),
    ("Radeon RX 9070 16GB", "AMD", 16, 86, False, False),
    ("Radeon RX 9070 XT 16GB", "AMD", 16, 92, False, False),
    ("Intel Arc B570 10GB", "Intel", 10, 56, False, False),
    ("Intel Arc B580 12GB", "Intel", 12, 62, False, False),
]


def normalize(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"\(.*?\)", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def parse_float(val) -> float | None:
    if val is None:
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(val).replace(",", "."))
    return float(m.group(0)) if m else None


def parse_int(val) -> int | None:
    f = parse_float(val)
    return int(round(f)) if f is not None else None


def passmark_cpu_to_score(passmark: float | None, cores: int | None) -> int:
    if passmark and passmark > 0:
        # Escala calibrada: ~60000 PassMark ≈ 100, ~15000 ≈ 55
        return max(15, min(100, round((passmark / 55000.0) ** 0.65 * 100)))
    if cores:
        return max(20, min(90, 25 + cores * 4))
    return 50


def upsert_cpu(cur, name: str, cores: int | None, boost_ghz: float | None, score: int | None, is_laptop: bool) -> str:
    norm = normalize(name)
    if not norm:
        return "skipped"

    cur.execute("SELECT id, benchmark_score FROM cpus WHERE normalized_name = %s LIMIT 1", (norm,))
    row = cur.fetchone()
    if row:
        cur.execute(
            """
            UPDATE cpus
            SET core_count = COALESCE(%s, core_count),
                boost_clock_ghz = COALESCE(%s, boost_clock_ghz),
                benchmark_score = COALESCE(%s, benchmark_score),
                is_laptop = %s
            WHERE id = %s
            """,
            (cores, boost_ghz, score, is_laptop, row["id"]),
        )
        return "updated"

    cur.execute(
        """
        INSERT INTO cpus (name, normalized_name, core_count, boost_clock_ghz, benchmark_score, is_laptop)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (name.strip(), norm, cores, boost_ghz, score, is_laptop),
    )
    return "inserted"


def upsert_gpu(
    cur,
    chipset: str,
    manufacturer: str | None,
    vram_gb: float | None,
    score: int | None,
    is_laptop: bool,
    is_integrated: bool,
) -> str:
    norm = normalize(chipset)
    if not norm:
        return "skipped"

    cur.execute("SELECT id, benchmark_score FROM gpus WHERE normalized_name = %s LIMIT 1", (norm,))
    row = cur.fetchone()
    if row:
        cur.execute(
            """
            UPDATE gpus
            SET manufacturer = COALESCE(%s, manufacturer),
                vram_gb = COALESCE(%s, vram_gb),
                benchmark_score = COALESCE(%s, benchmark_score),
                is_laptop = %s,
                is_integrated = %s
            WHERE id = %s
            """,
            (manufacturer, vram_gb, score, is_laptop, is_integrated, row["id"]),
        )
        return "updated"

    cur.execute(
        """
        INSERT INTO gpus (chipset, normalized_name, manufacturer, vram_gb, benchmark_score, is_laptop, is_integrated)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (chipset.strip(), norm, manufacturer, vram_gb, score, is_laptop, is_integrated),
    )
    return "inserted"


def fetch_text(source: str, timeout: int = 15) -> str | None:
    path = Path(source)
    if path.exists():
        return path.read_text(encoding="utf-8", errors="ignore")
    try:
        req = urllib.request.Request(source, headers={"User-Agent": "CanITuneIt-ETL/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception as exc:
        print(f"  [aviso] não foi possível ler {source}: {exc}")
        return None


def ingest_cpu_csv(cur, csv_text: str) -> tuple[int, int]:
    inserted = updated = 0
    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        low = {k.strip().lower(): v for k, v in row.items() if k}
        name = (
            low.get("name")
            or low.get("processor")
            or low.get("model")
            or low.get("cpu_name")
            or ""
        ).strip()
        if not name or len(name) < 4:
            continue

        cores = parse_int(low.get("cores") or low.get("core_count") or low.get("total_cores"))
        boost = parse_float(low.get("boost_clock") or low.get("max_turbo_frequency") or low.get("turbo_clock"))
        if boost and boost > 100:  # MHz -> GHz
            boost = round(boost / 1000.0, 2)

        passmark = parse_float(low.get("passmark") or low.get("cpu_mark") or low.get("benchmark"))
        score = passmark_cpu_to_score(passmark, cores)
        is_laptop = bool(
            LAPTOP_CPU_RE.search(name)
            or "mobile" in str(low.get("vertical_segment") or low.get("segment") or "").lower()
            or "laptop" in str(low.get("vertical_segment") or low.get("segment") or "").lower()
        )

        res = upsert_cpu(cur, name, cores, boost, score, is_laptop)
        if res == "inserted":
            inserted += 1
        elif res == "updated":
            updated += 1
    return inserted, updated


def ingest_gpu_json(cur, json_text: str) -> tuple[int, int]:
    inserted = updated = 0
    try:
        data = json.loads(json_text)
    except Exception:
        return 0, 0

    items = data if isinstance(data, list) else (data.get("gpus") or list(data.values()))
    for item in items:
        if not isinstance(item, dict):
            continue
        low = {str(k).strip().lower(): v for k, v in item.items()}
        name = str(low.get("name") or low.get("chipset") or low.get("model") or "").strip()
        if not name or len(name) < 4:
            continue

        manufacturer = low.get("manufacturer") or low.get("vendor") or (
            "NVIDIA" if any(k in name.lower() for k in ("rtx", "gtx", "geforce")) else
            "AMD" if any(k in name.lower() for k in ("radeon", "rx ")) else
            "Intel" if any(k in name.lower() for k in ("intel", "arc", "iris", "uhd")) else None
        )
        vram = parse_float(low.get("vram_gb") or low.get("memory_size") or low.get("vram"))
        if vram and vram > 256:  # MB -> GB
            vram = round(vram / 1024.0, 1)

        is_laptop = bool(LAPTOP_GPU_RE.search(name))
        is_integrated = bool(INTEGRATED_GPU_RE.search(name))

        # Só atualiza/insere se não sobrescrever score já calibrado com None
        res = upsert_gpu(cur, name, manufacturer, vram, None, is_laptop, is_integrated)
        if res == "inserted":
            inserted += 1
        elif res == "updated":
            updated += 1
    return inserted, updated


def main():
    parser = argparse.ArgumentParser(description="Enriquece tabelas cpus e gpus no Postgres.")
    parser.add_argument("--cpu-csv", nargs="*", default=[], help="Caminhos locais ou URLs de CSV de CPUs")
    parser.add_argument("--gpu-json", nargs="*", default=[], help="Caminhos locais ou URLs de JSON de GPUs")
    parser.add_argument("--skip-remote", action="store_true", help="Roda apenas o pacote curado local")
    args = parser.parse_args()

    cpu_sources = list(args.cpu_csv) + ([] if args.skip_remote else DEFAULT_CPU_CSV_URLS)
    gpu_sources = list(args.gpu_json) + ([] if args.skip_remote else DEFAULT_GPU_JSON_URLS)

    with get_conn() as conn:
        with conn.cursor() as cur:
            # 1. Fontes externas (se acessíveis)
            for src in cpu_sources:
                print(f"[CPU] Tentando carregar: {src}")
                txt = fetch_text(src)
                if txt:
                    ins, upd = ingest_cpu_csv(cur, txt)
                    print(f"  -> {ins} inseridas, {upd} atualizadas")

            for src in gpu_sources:
                print(f"[GPU] Tentando carregar: {src}")
                txt = fetch_text(src)
                if txt:
                    ins, upd = ingest_gpu_json(cur, txt)
                    print(f"  -> {ins} inseridas, {upd} atualizadas")

            # 2. Pacote calibrado recente (roda por último para garantir scores exatos nas peças principais)
            c_ins = c_upd = 0
            for name, cores, boost, score, is_laptop in CURATED_CPUS:
                r = upsert_cpu(cur, name, cores, boost, score, is_laptop)
                c_ins += (r == "inserted")
                c_upd += (r == "updated")

            g_ins = g_upd = 0
            for chipset, mfr, vram, score, is_laptop, is_integrated in CURATED_GPUS:
                r = upsert_gpu(cur, chipset, mfr, vram, score, is_laptop, is_integrated)
                g_ins += (r == "inserted")
                g_upd += (r == "updated")

            cur.execute("SELECT COUNT(*) AS total FROM cpus")
            total_cpus = cur.fetchone()["total"]
            cur.execute("SELECT COUNT(*) AS total FROM gpus")
            total_gpus = cur.fetchone()["total"]

        conn.commit()

    print("\n=== Enriquecimento concluído ===")
    print(f"Pacote curado CPUs : +{c_ins} novas, {c_upd} atualizadas (Total no banco: {total_cpus})")
    print(f"Pacote curado GPUs : +{g_ins} novas, {g_upd} atualizadas (Total no banco: {total_gpus})")


if __name__ == "__main__":
    main()
