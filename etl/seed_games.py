import json
import psycopg2
from psycopg2.extras import execute_values

DB_CONFIG = {
    "host": "localhost",
    "port": 5432,
    "dbname": "hardware_specs",
    "user": "admin",
    "password": "admin_password",
}

# 1. Calibração de scores (escala 1–100) para hardware recente ausente nos CSVs de 2022
MODERN_GPU_SCORES = [
    # (padrão ILIKE no normalized_name, benchmark_score, g3d_mark aproximado)
    ("geforce rtx 5090%", 100, 48000),
    ("geforce rtx 5080%", 96, 38500),
    ("geforce rtx 5070 ti%", 91, 33000),
    ("geforce rtx 5070%", 84, 28500),
    ("geforce rtx 5060 ti%", 76, 23500),
    ("geforce rtx 5060%", 68, 20000),
    ("geforce rtx 5050%", 52, 14500),
    ("geforce rtx 4090%", 98, 39000),
    ("geforce rtx 4080 super%", 93, 35000),
    ("geforce rtx 4080%", 91, 34200),
    ("geforce rtx 4070 ti super%", 88, 32000),
    ("geforce rtx 4070 ti%", 85, 31000),
    ("geforce rtx 4070 super%", 82, 29500),
    ("geforce rtx 4070%", 78, 27000),
    ("geforce rtx 4060 ti%", 70, 22500),
    ("geforce rtx 4060%", 62, 19500),
    ("radeon rx 9070 xt%", 90, 32500),
    ("radeon rx 9070%", 83, 28000),
    ("radeon rx 9060 xt%", 72, 22500),
    ("radeon rx 7900 xtx%", 92, 31500),
    ("radeon rx 7900 xt%", 86, 28500),
    ("radeon rx 7900 gre%", 80, 26000),
    ("radeon rx 7800 xt%", 78, 25000),
    ("radeon rx 7700 xt%", 72, 22500),
    ("radeon rx 7600 xt%", 60, 17800),
    ("radeon rx 7600%", 58, 16800),
    ("arc b580%", 64, 19200),
    ("arc b570%", 56, 16500),
    ("intel iris xe%", 14, 2700),
    ("radeon 780m%", 24, 6800),
    ("radeon 760m%", 19, 5200),
]

MODERN_CPU_SCORES = [
    ("amd ryzen 9 9950x%", 100, 66000),
    ("amd ryzen 9 9900x%", 95, 55000),
    ("amd ryzen 7 9800x3d%", 92, 41000),
    ("amd ryzen 7 9700x%", 86, 37500),
    ("amd ryzen 5 9600x%", 76, 30500),
    ("amd ryzen 9 7950x%", 98, 63000),
    ("amd ryzen 9 7900x%", 92, 52000),
    ("amd ryzen 7 7800x3d%", 85, 34500),
    ("amd ryzen 7 7700%", 80, 35500),
    ("amd ryzen 5 7600%", 72, 28500),
    ("amd ryzen 5 7500f%", 70, 27000),
    ("amd ryzen 7 5700x3d%", 74, 26500),
    ("amd ryzen 5 5600%", 60, 21600),
    ("intel core ultra 9 285%", 99, 66500),
    ("intel core ultra 7 265%", 94, 58000),
    ("intel core ultra 5 245%", 84, 43000),
    ("intel core i9 14900%", 97, 60000),
    ("intel core i7 14700%", 91, 53000),
    ("intel core i5 14600%", 82, 39000),
    ("intel core i5 14400%", 70, 27000),
    ("intel core i9 13900%", 95, 58500),
    ("intel core i7 13700%", 88, 46500),
    ("intel core i5 13600%", 79, 38000),
    ("intel core i5 13400%", 68, 25500),
]

# 2. Catálogo inicial de jogos
GAMES = [
    # (slug, title, steam_appid, min_gpu, rec_gpu, min_cpu, min_ram_gb, requires_ssd)
    ("red-dead-redemption-2", "Red Dead Redemption 2", 1174180, 12, 48, 28, 8, False),
    ("cyberpunk-2077", "Cyberpunk 2077", 1091500, 24, 62, 40, 12, True),
    ("elden-ring", "Elden Ring", 1245620, 20, 50, 35, 12, True),
    ("resident-evil-4", "Resident Evil 4 Remake", 2050650, 22, 55, 35, 8, True),
    ("fortnite", "Fortnite", 0, 10, 42, 22, 8, False),
    ("black-myth-wukong", "Black Myth: Wukong", 2358720, 32, 68, 45, 16, True),
    ("counter-strike-2", "Counter-Strike 2", 730, 8, 35, 20, 8, False),
    ("gta-v", "Grand Theft Auto V", 271590, 6, 28, 18, 8, False),
]

# 3. Perfis específicos (Jogo + GPU alvo + opções exatas do menu)
GAME_PROFILES = [
    {
        "game_slug": "red-dead-redemption-2",
        "gpu_pattern": "intel iris xe%",
        "resolution": "1280x720",
        "fps": 30,
        "api": "Vulkan",
        "upscaler": "FSR 2.0 Quality",
        "settings": {
            "Texture Quality": "High (baixo impacto em VRAM compartilhada 16GB+)",
            "Lighting Quality": "Low",
            "Volumetric Quality (Near/Far)": "Low",
            "Water Physics Quality": "0 / Minimum",
            "Shadow Quality": "Medium",
            "Tree Tessellation": "Off",
            "Triple Buffering": "Off",
        },
        "notes": "Use Vulkan em vez de DX12 para estabilidade de frametime em integradas Intel. Trave em 30 FPS pelo RTSS ou driver para evitar engasgos.",
    },
    {
        "game_slug": "red-dead-redemption-2",
        "gpu_pattern": "radeon rx 7600%",
        "resolution": "1920x1080",
        "fps": 78,
        "api": "Vulkan",
        "upscaler": "TAA Medium (Nativo)",
        "settings": {
            "Texture Quality": "Ultra",
            "Lighting Quality": "Medium (evita queda à noite)",
            "Volumetric Quality (Near/Far)": "Medium",
            "Water Physics Quality": "50%",
            "Shadow Quality": "High",
            "Reflection Quality": "Medium",
            "Tree Tessellation": "Off",
        },
        "notes": "Volumetric Lighting no Ultra derruba até 25% do FPS sem ganho visual proporcional. Deixar em Medium entrega 75+ FPS constantes.",
    },
    {
        "game_slug": "cyberpunk-2077",
        "gpu_pattern": "geforce rtx 3060 12gb%",
        "resolution": "1920x1080",
        "fps": 65,
        "api": "DX12",
        "upscaler": "DLSS Quality",
        "settings": {
            "Volumetric Fog Resolution": "Medium",
            "Volumetric Cloud Quality": "Medium",
            "Screen Space Reflections": "High",
            "Cascaded Shadows Resolution": "Medium",
            "Crowd Density": "Medium",
            "Ray Tracing": "Off",
        },
        "notes": "Crowd Density no Medium alivia muito o uso de CPU no centro de Night City. Instale obrigatoriamente em SSD NVMe/SATA.",
    },
    {
        "game_slug": "cyberpunk-2077",
        "gpu_pattern": "radeon rx 7600%",
        "resolution": "1920x1080",
        "fps": 72,
        "api": "DX12",
        "upscaler": "FSR 2.1 Quality",
        "settings": {
            "Texture Quality": "High",
            "Volumetric Fog Resolution": "Medium",
            "Screen Space Reflections": "High",
            "Cascaded Shadows Resolution": "Medium",
            "Ray Tracing": "Off",
        },
        "notes": "Ative FSR 3 Frame Generation apenas se o FPS base já estiver acima de 55 FPS para manter a latência baixa.",
    },
    {
        "game_slug": "elden-ring",
        "gpu_pattern": "geforce gtx 1660 super%",
        "resolution": "1920x1080",
        "fps": 55,
        "api": "DX12",
        "upscaler": "Nativo",
        "settings": {
            "Texture Quality": "High",
            "Volumetric Quality": "Medium",
            "Shadow Quality": "Medium",
            "Grass Quality": "Medium",
            "Effects Quality": "Medium",
            "Ray Tracing": "Off",
        },
        "notes": "Desative Ray Tracing (adicionado via patch) pois derruba drasticamente o FPS. O jogo tem trava nativa de 60 FPS.",
    },
    {
        "game_slug": "resident-evil-4",
        "gpu_pattern": "radeon rx 6600%",
        "resolution": "1920x1080",
        "fps": 70,
        "api": "DX12",
        "upscaler": "FSR 2.1 Quality",
        "settings": {
            "Texture Quality": "High (2GB)",
            "Hair Strands": "Off",
            "Shadow Quality": "High",
            "Volumetric Lighting": "Medium",
            "Ray Tracing": "Off",
        },
        "notes": "Manter Texture Quality em 2GB ou 3GB evita crash de D3D fatal em placas de 8GB de VRAM. Desligar Hair Strands ganha ~12% de FPS.",
    },
    {
        "game_slug": "fortnite",
        "gpu_pattern": "intel iris xe%",
        "resolution": "1280x720",
        "fps": 60,
        "api": "Performance Mode (DX11)",
        "upscaler": "TSR Low (75% 3D Res)",
        "settings": {
            "Rendering Mode": "Performance - Lower Graphical Fidelity",
            "View Distance": "Medium",
            "Textures": "Low",
            "Meshes": "Low",
            "Nanite / Lumen": "Off",
        },
        "notes": "No modo Performance o jogo roda fluido até em integradas. Garanta dual-channel de RAM para evitar quedas bruscas em trocações.",
    },
    {
        "game_slug": "black-myth-wukong",
        "gpu_pattern": "radeon rx 7600%",
        "resolution": "1920x1080",
        "fps": 62,
        "api": "DX12",
        "upscaler": "FSR 65% + Frame Generation",
        "settings": {
            "Global Illumination": "Medium",
            "Shadow Quality": "Medium",
            "Reflection Quality": "Low",
            "Hair Quality": "Medium",
            "Texture Quality": "High",
            "Foliage Quality": "High",
        },
        "notes": "Global Illumination e Shadows são os maiores vilões da Unreal Engine 5. Em Medium com Texture High o visual continua excelente.",
    },
]

# 4. Recomendações de upgrade (base para afiliados)
UPGRADES = [
    # (category, target_ram_type, target_form_factor, min_score_provided, product_name, affiliate_url, tier)
    ("gpu", None, "desktop", 48, "AMD Radeon RX 6600 8GB", "https://exemplo.com/afiliado/rx-6600", "budget"),
    ("gpu", None, "desktop", 58, "AMD Radeon RX 7600 8GB", "https://exemplo.com/afiliado/rx-7600", "sweet_spot"),
    ("gpu", None, "desktop", 62, "NVIDIA GeForce RTX 4060 8GB", "https://exemplo.com/afiliado/rtx-4060", "sweet_spot"),
    ("gpu", None, "desktop", 78, "NVIDIA GeForce RTX 5070 12GB", "https://exemplo.com/afiliado/rtx-5070", "high_end"),
    ("ram", "DDR3", "desktop", 16, "Kit 16GB (2x8GB) DDR3 1600MHz", "https://exemplo.com/afiliado/ram-ddr3-16gb", "budget"),
    ("ram", "DDR4", "desktop", 16, "Kit 16GB (2x8GB) DDR4 3200MHz CL16", "https://exemplo.com/afiliado/ram-ddr4-16gb", "sweet_spot"),
    ("ram", "DDR4", "laptop", 16, "Memória 16GB DDR4 3200MHz SO-DIMM (Notebook)", "https://exemplo.com/afiliado/ram-ddr4-sodimm", "sweet_spot"),
    ("ram", "DDR5", "desktop", 32, "Kit 32GB (2x16GB) DDR5 6000MHz CL30", "https://exemplo.com/afiliado/ram-ddr5-32gb", "high_end"),
    ("ssd", None, "desktop", 1000, "SSD NVMe 1TB PCIe 4.0 (Kingston NV3 / Crucial P3 Plus)", "https://exemplo.com/afiliado/ssd-nvme-1tb", "sweet_spot"),
    ("laptop", None, "laptop", 55, "Notebook Gamer RTX 3050 / RTX 4050 16GB RAM", "https://exemplo.com/afiliado/notebook-rtx", "sweet_spot"),
]


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cur:
            # 1. Calibra GPUs modernas
            gpu_updated = 0
            for pattern, score, g3d in MODERN_GPU_SCORES:
                cur.execute(
                    """
                    UPDATE gpus
                    SET benchmark_score = %s,
                        g3d_mark = COALESCE(g3d_mark, %s)
                    WHERE normalized_name LIKE %s AND benchmark_score IS NULL
                    """,
                    (score, g3d, pattern),
                )
                gpu_updated += cur.rowcount

            # 2. Calibra CPUs modernas
            cpu_updated = 0
            for pattern, score, cmark in MODERN_CPU_SCORES:
                cur.execute(
                    """
                    UPDATE cpus
                    SET benchmark_score = %s,
                        cpu_mark = COALESCE(cpu_mark, %s)
                    WHERE normalized_name LIKE %s AND benchmark_score IS NULL
                    """,
                    (score, cmark, pattern),
                )
                cpu_updated += cur.rowcount

            # 3. Insere jogos
            execute_values(
                cur,
                """
                INSERT INTO games (slug, title, steam_appid, min_gpu_score, rec_gpu_score, min_cpu_score, min_ram_gb, requires_ssd)
                VALUES %s
                ON CONFLICT (slug) DO UPDATE SET
                    min_gpu_score = EXCLUDED.min_gpu_score,
                    rec_gpu_score = EXCLUDED.rec_gpu_score,
                    min_cpu_score = EXCLUDED.min_cpu_score,
                    min_ram_gb = EXCLUDED.min_ram_gb,
                    requires_ssd = EXCLUDED.requires_ssd
                """,
                GAMES,
            )

            # 4. Insere perfis de jogos
            cur.execute("TRUNCATE TABLE game_profiles RESTART IDENTITY;")
            profiles_inserted = 0
            for p in GAME_PROFILES:
                cur.execute("SELECT id FROM games WHERE slug = %s", (p["game_slug"],))
                game_row = cur.fetchone()
                cur.execute(
                    "SELECT id FROM gpus WHERE normalized_name LIKE %s ORDER BY benchmark_score DESC NULLS LAST LIMIT 1",
                    (p["gpu_pattern"],),
                )
                gpu_row = cur.fetchone()
                if game_row:
                    cur.execute(
                        """
                        INSERT INTO game_profiles (
                            game_id, gpu_id, target_resolution, estimated_fps,
                            graphics_api, upscaler, settings_json, tweaks_notes, verified
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE)
                        """,
                        (
                            game_row[0],
                            gpu_row[0] if gpu_row else None,
                            p["resolution"],
                            p["fps"],
                            p["api"],
                            p["upscaler"],
                            json.dumps(p["settings"], ensure_ascii=False),
                            p["notes"],
                        ),
                    )
                    profiles_inserted += 1

            # 5. Insere recomendações de upgrade
            cur.execute("TRUNCATE TABLE upgrade_recommendations RESTART IDENTITY;")
            execute_values(
                cur,
                """
                INSERT INTO upgrade_recommendations (
                    category, target_ram_type, target_form_factor,
                    min_score_provided, product_name, affiliate_url, tier
                ) VALUES %s
                """,
                UPGRADES,
            )

        conn.commit()
        print(f"[OK] GPUs modernas calibradas: {gpu_updated}")
        print(f"[OK] CPUs modernas calibradas: {cpu_updated}")
        print(f"[OK] Jogos cadastrados: {len(GAMES)}")
        print(f"[OK] Perfis de configuração inseridos: {profiles_inserted}")
        print(f"[OK] Recomendações de upgrade inseridas: {len(UPGRADES)}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
