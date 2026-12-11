from web.db import get_conn
from web.services.upgrades import build_store_links

# (category, tier, product_name, brand, target_score, ram_type, socket, is_laptop, store, seller_badge, price_brl, search_query)
SEED_OFFERS = [
    # --- SSDs NVMe (Desktop e Notebook) ---
    ("ssd", "entry", "SSD Kingston NV3 1TB M.2 2280 NVMe PCIe 4.0", "Kingston", None, None, None, False, "Amazon", "4★+ / Prime", 419.90, "SSD Kingston NV3 1TB NVMe M.2"),
    ("ssd", "entry", "SSD Kingston NV3 1TB M.2 2280 NVMe PCIe 4.0", "Kingston", None, None, None, True, "Amazon", "4★+ / Prime", 419.90, "SSD Kingston NV3 1TB NVMe M.2"),
    ("ssd", "mid", "SSD WD Blue SN580 1TB M.2 2280 NVMe PCIe 4.0", "Western Digital", None, None, None, False, "Mercado Livre", "Loja Oficial", 459.00, "SSD WD Blue SN580 1TB NVMe"),
    ("ssd", "mid", "SSD WD Blue SN580 1TB M.2 2280 NVMe PCIe 4.0", "Western Digital", None, None, None, True, "Mercado Livre", "Loja Oficial", 459.00, "SSD WD Blue SN580 1TB NVMe"),
    ("ssd", "high", "SSD XPG Gammix S70 Blade 1TB NVMe PCIe 4.0", "XPG", None, None, None, False, "Amazon", "4★+ / Prime", 599.00, "SSD XPG Gammix S70 Blade 1TB NVMe"),
    ("ssd", "high", "SSD XPG Gammix S70 Blade 1TB NVMe PCIe 4.0", "XPG", None, None, None, True, "Amazon", "4★+ / Prime", 599.00, "SSD XPG Gammix S70 Blade 1TB NVMe"),

    # --- Memória RAM Desktop (DIMM) ---
    ("ram", "entry", "Memória Kingston Fury Beast 8GB DDR4 3200MHz", "Kingston", None, "DDR4", None, False, "Amazon", "4★+ / Prime", 159.90, "Memoria Kingston Fury Beast 8GB DDR4 3200MHz"),
    ("ram", "mid", "Memória Kingston Fury Beast 16GB (1x16GB) DDR4 3200MHz", "Kingston", None, "DDR4", None, False, "Mercado Livre", "Loja Oficial", 289.90, "Memoria Kingston Fury Beast 16GB DDR4 3200MHz"),
    ("ram", "mid", "Memória Corsair Vengeance 16GB (1x16GB) DDR5 5200MHz", "Corsair", None, "DDR5", None, False, "Amazon", "4★+ / Prime", 429.00, "Memoria Corsair Vengeance 16GB DDR5 5200MHz"),
    ("ram", "entry", "Memória Kingston 8GB DDR3 1600MHz Desktop", "Kingston", None, "DDR3", None, False, "Mercado Livre", "Novo / Lojas", 89.90, "Memoria Kingston 8GB DDR3 1600MHz Desktop"),

    # --- Memória RAM Notebook (SO-DIMM) ---
    ("ram", "entry", "Memória Kingston 8GB DDR4 3200MHz Notebook SO-DIMM", "Kingston", None, "DDR4", None, True, "Amazon", "4★+ / Prime", 149.90, "Memoria Kingston 8GB DDR4 3200MHz Notebook SODIMM"),
    ("ram", "mid", "Memória Crucial 16GB DDR4 3200MHz Notebook SO-DIMM", "Crucial", None, "DDR4", None, True, "Mercado Livre", "Loja Oficial", 279.00, "Memoria Crucial 16GB DDR4 3200MHz Notebook SODIMM"),
    ("ram", "mid", "Memória Crucial 16GB DDR5 4800MHz Notebook SO-DIMM", "Crucial", None, "DDR5", None, True, "Amazon", "4★+ / Prime", 399.00, "Memoria Crucial 16GB DDR5 4800MHz Notebook SODIMM"),

    # --- GPUs Desktop ---
    ("gpu", "entry", "Placa de Vídeo AMD Radeon RX 6600 8GB GDDR6", "ASRock", 48, None, None, False, "Amazon", "4★+ / Prime", 1499.00, "Placa de Video RX 6600 8GB"),
    ("gpu", "mid", "Placa de Vídeo AMD Radeon RX 7600 8GB GDDR6", "Gigabyte", 58, None, None, False, "Mercado Livre", "Loja Oficial", 1799.00, "Placa de Video RX 7600 8GB"),
    ("gpu", "mid", "Placa de Vídeo Galax GeForce RTX 4060 8GB GDDR6", "Galax", 60, None, None, False, "Amazon", "4★+ / Prime", 2199.00, "Placa de Video RTX 4060 8GB"),
    ("gpu", "mid", "Placa de Vídeo Intel Arc B580 12GB GDDR6", "ASRock", 62, None, None, False, "Mercado Livre", "Novo / Lojas", 2099.00, "Placa de Video Intel Arc B580 12GB"),
    ("gpu", "high", "Placa de Vídeo GeForce RTX 5060 8GB GDDR7", "MSI", 68, None, None, False, "Amazon", "4★+ / Prime", 2599.00, "Placa de Video RTX 5060 8GB"),
    ("gpu", "high", "Placa de Vídeo AMD Radeon RX 7700 XT 12GB GDDR6", "Sapphire", 74, None, None, False, "Mercado Livre", "Loja Oficial", 3199.00, "Placa de Video RX 7700 XT 12GB"),
    ("gpu", "high", "Placa de Vídeo GeForce RTX 5070 12GB GDDR7", "Galax", 85, None, None, False, "Amazon", "4★+ / Prime", 4499.00, "Placa de Video RTX 5070 12GB"),

    # --- CPUs Desktop (por Socket) ---
    ("cpu", "mid", "Processador AMD Ryzen 5 5600 (AM4)", "AMD", 66, None, "AM4", False, "Amazon", "4★+ / Prime", 849.00, "Processador AMD Ryzen 5 5600 AM4"),
    ("cpu", "high", "Processador AMD Ryzen 7 5700X3D (AM4)", "AMD", 78, None, "AM4", False, "Mercado Livre", "Loja Oficial", 1499.00, "Processador AMD Ryzen 7 5700X3D AM4"),
    ("cpu", "mid", "Processador AMD Ryzen 5 7600 (AM5)", "AMD", 76, None, "AM5", False, "Amazon", "4★+ / Prime", 1349.00, "Processador AMD Ryzen 5 7600 AM5"),
    ("cpu", "high", "Processador AMD Ryzen 7 7800X3D (AM5)", "AMD", 95, None, "AM5", False, "Mercado Livre", "Loja Oficial", 2699.00, "Processador AMD Ryzen 7 7800X3D AM5"),
    ("cpu", "mid", "Processador Intel Core i5-12400F (LGA1700)", "Intel", 66, None, "LGA1700", False, "Amazon", "4★+ / Prime", 799.00, "Processador Intel Core i5 12400F LGA1700"),
    ("cpu", "high", "Processador Intel Core i5-14600KF (LGA1700)", "Intel", 84, None, "LGA1700", False, "Mercado Livre", "Loja Oficial", 1649.00, "Processador Intel Core i5 14600KF LGA1700"),
]


def main():
    inserted = updated = 0
    with get_conn() as conn:
        with conn.cursor() as cur:
            for item in SEED_OFFERS:
                (
                    category, tier, product_name, brand, target_score,
                    ram_type, socket, is_laptop, store, seller_badge,
                    price_brl, search_query,
                ) = item

                links = build_store_links(search_query)
                store_map = {l["store"].lower(): l["url"] for l in links}
                affiliate_url = store_map.get(store.lower(), links[0]["url"])

                cur.execute(
                    """
                    SELECT id FROM upgrade_offers
                    WHERE product_name = %s AND is_laptop = %s
                    LIMIT 1
                    """,
                    (product_name, is_laptop),
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        """
                        UPDATE upgrade_offers
                        SET tier = %s, brand = %s, target_score = %s, ram_type = %s,
                            socket = %s, store = %s, seller_badge = %s, price_brl = %s,
                            affiliate_url = %s, search_query = %s, active = TRUE, updated_at = NOW()
                        WHERE id = %s
                        """,
                        (
                            tier, brand, target_score, ram_type, socket,
                            store, seller_badge, price_brl, affiliate_url, search_query,
                            row["id"],
                        ),
                    )
                    updated += 1
                else:
                    cur.execute(
                        """
                        INSERT INTO upgrade_offers (
                            category, tier, product_name, brand, target_score,
                            ram_type, socket, is_laptop, store, seller_badge,
                            price_brl, affiliate_url, search_query
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            category, tier, product_name, brand, target_score,
                            ram_type, socket, is_laptop, store, seller_badge,
                            price_brl, affiliate_url, search_query,
                        ),
                    )
                    inserted += 1
        conn.commit()

    print(f"Seed de upgrades concluído: +{inserted} inseridos, {updated} atualizados.")


if __name__ == "__main__":
    main()
