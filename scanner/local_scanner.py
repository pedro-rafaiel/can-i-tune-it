import json
import os
import subprocess
import threading
import tkinter as tk
from tkinter import ttk
import urllib.parse
import urllib.request
import webbrowser

API_BASE = os.getenv("CITI_API_BASE", "https://canituneit.com.br").rstrip("/")

VIRTUAL_GPU_KEYWORDS = (
    "parsec",
    "virtual",
    "microsoft basic display",
    "remote desktop",
    "rdp",
    "citrix",
    "luminoncore",
    "indirect display",
)

OEM_PLACEHOLDERS = (
    "to be filled",
    "default string",
    "not applicable",
    "not specified",
    "system product",
    "unknown",
    "none",
)

# Paleta alinhada ao frontend (Can I Tune It)
BG_SURFACE = "#0B0E14"
BG_CARD = "#131822"
BG_CARD_LOW = "#10141D"
BORDER = "#232B3A"
TEXT_PRIMARY = "#EFF0F9"
TEXT_MUTED = "#A7ABB9"
ACCENT = "#3B82F6"
ACCENT_HOVER = "#4D8EFF"
SUCCESS = "#22C55E"
ERROR = "#FF5449"


def run_ps(command: str) -> str:
    full_cmd = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        command,
    ]
    res = subprocess.run(
        full_cmd,
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return res.stdout.strip()


def get_gpus() -> list[dict]:
    raw = run_ps(
        "Get-CimInstance Win32_VideoController | "
        "Select-Object Name, AdapterRAM, PNPDeviceID | ConvertTo-Json -Compress"
    )
    if not raw:
        return []
    data = json.loads(raw)
    gpus = data if isinstance(data, list) else [data]
    return [
        g for g in gpus
        if g.get("Name") and not any(k in g["Name"].lower() for k in VIRTUAL_GPU_KEYWORDS)
    ]


def get_cpu() -> dict:
    raw = run_ps(
        "Get-CimInstance Win32_Processor | "
        "Select-Object -First 1 Name, NumberOfCores, MaxClockSpeed | ConvertTo-Json -Compress"
    )
    return json.loads(raw) if raw else {}


def _clean_mobo_manufacturer(raw: str) -> str:
    s = (raw or "").strip()
    low = s.lower()
    if not s or any(p in low for p in OEM_PLACEHOLDERS):
        return ""
    if "asustek" in low or low.startswith("asus"):
        return "ASUS"
    if "micro-star" in low or "micro star" in low or low == "msi":
        return "MSI"
    if "gigabyte" in low:
        return "Gigabyte"
    if "asrock" in low:
        return "ASRock"
    if "biostar" in low:
        return "Biostar"
    if "colorful" in low:
        return "Colorful"
    if "maxsun" in low:
        return "Maxsun"
    if "evga" in low:
        return "EVGA"
    if "nzxt" in low:
        return "NZXT"
    return s


def get_motherboard() -> str:
    raw = run_ps(
        "Get-CimInstance Win32_BaseBoard | "
        "Select-Object -First 1 Manufacturer, Product | ConvertTo-Json -Compress"
    )
    if not raw:
        return ""
    data = json.loads(raw)
    brand = _clean_mobo_manufacturer(data.get("Manufacturer", ""))
    product = str(data.get("Product") or "").strip()
    if any(p in product.lower() for p in OEM_PLACEHOLDERS):
        product = ""
    if not product:
        return ""
    if brand and product.lower().startswith(brand.lower()):
        return product
    return f"{brand} {product}".strip()


def get_ram_info(is_laptop: bool) -> dict:
    raw = run_ps(
        "Get-CimInstance Win32_PhysicalMemory | "
        "Select-Object Capacity, Speed, SMBIOSMemoryType, MemoryType, DeviceLocator, BankLabel | ConvertTo-Json -Compress"
    )
    if not raw:
        return {"sticks": 1, "stick_gb": 8, "ram_type": "DDR4", "is_dual_channel": False}

    data = json.loads(raw)
    sticks = data if isinstance(data, list) else [data]
    count = len(sticks)

    capacities_gb = [
        max(1, round(int(s.get("Capacity", 0)) / (1024**3)))
        for s in sticks if s.get("Capacity")
    ]
    stick_gb = capacities_gb[0] if capacities_gb else 8

    smbios_map = {
        24: "DDR3",
        26: "DDR4",
        30: "DDR4",  # LPDDR4
        34: "DDR5",
        35: "DDR5",  # LPDDR5
    }
    raw_type = sticks[0].get("SMBIOSMemoryType") or sticks[0].get("MemoryType") or 26
    ram_type = smbios_map.get(int(raw_type), "DDR4")

    locators = {
        f"{s.get('BankLabel', '')}|{s.get('DeviceLocator', '')}"
        for s in sticks
    }
    is_dual_channel = count >= 2 and (is_laptop or len(locators) >= 2)

    return {
        "sticks": min(4, max(1, count)),
        "stick_gb": stick_gb,
        "ram_type": ram_type,
        "is_dual_channel": is_dual_channel,
    }


def get_storage_and_chassis() -> dict:
    ssd_raw = run_ps(
        "Get-PhysicalDisk | Select-Object MediaType, BusType | ConvertTo-Json -Compress"
    )
    has_ssd = True
    if ssd_raw:
        disks = json.loads(ssd_raw)
        disks = disks if isinstance(disks, list) else [disks]
        has_ssd = any(
            str(d.get("MediaType")) in ("4", "SSD") or str(d.get("BusType")) == "NVMe"
            for d in disks
        )

    chassis_raw = run_ps(
        "(Get-CimInstance Win32_SystemEnclosure).ChassisTypes | ConvertTo-Json -Compress"
    )
    is_laptop = False
    if chassis_raw:
        types = json.loads(chassis_raw)
        types = types if isinstance(types, list) else [types]
        laptop_codes = {8, 9, 10, 14, 30, 31, 32}
        is_laptop = any(int(t) in laptop_codes for t in types if str(t).isdigit())

    return {"has_ssd": has_ssd, "is_laptop": is_laptop}


def collect_hardware(on_progress) -> dict:
    on_progress("1/4 · Lendo placa de vídeo (GPU)...", 20)
    gpus = get_gpus()
    gpu_names = [g.get("Name", "") for g in gpus if g.get("Name")]

    on_progress("2/4 · Lendo processador (CPU) e placa-mãe...", 45)
    cpu = get_cpu()
    mobo_name = get_motherboard()

    on_progress("3/4 · Verificando SSD e tipo de dispositivo...", 70)
    env = get_storage_and_chassis()

    on_progress("4/4 · Lendo pentes de RAM e Dual Channel...", 88)
    ram = get_ram_info(is_laptop=env["is_laptop"])

    return {
        "gpu_candidates": gpu_names,
        "cpu_name": cpu.get("Name", ""),
        "motherboard_name": "" if env["is_laptop"] else mobo_name,
        "ram_type": ram["ram_type"],
        "ram_sticks": ram["sticks"],
        "ram_stick_gb": ram["stick_gb"],
        "is_dual_channel": ram["is_dual_channel"],
        "has_ssd": env["has_ssd"],
        "is_laptop": env["is_laptop"],
    }


def resolve_on_server(payload: dict) -> dict:
    req = urllib.request.Request(
        f"{API_BASE}/api/scanner/resolve",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "CanITuneIt-Scanner/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


class ScannerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Can I Tune It — Scanner de Hardware")
        self.root.geometry("520x510")
        self.root.resizable(False, False)
        self.root.configure(bg=BG_SURFACE)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Blue.Horizontal.TProgressbar",
            troughcolor=BG_CARD_LOW,
            background=ACCENT,
            bordercolor=BORDER,
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            thickness=8,
        )

        self.target_url: str | None = None
        self._build_ui()

    def _build_ui(self):
        container = tk.Frame(self.root, bg=BG_SURFACE, padx=24, pady=22)
        container.pack(fill="both", expand=True)

        # Cabeçalho
        tk.Label(
            container,
            text="Can I Tune It",
            font=("Segoe UI", 16, "bold"),
            fg=TEXT_PRIMARY,
            bg=BG_SURFACE,
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            container,
            text="Autorização para leitura local de hardware",
            font=("Segoe UI", 10),
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            anchor="w",
        ).pack(fill="x", pady=(2, 14))

        # Card: O que será lido
        card_what = tk.Frame(
            container,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=16,
            pady=12,
        )
        card_what.pack(fill="x", pady=(0, 12))

        tk.Label(
            card_what,
            text="O que este utilitário faz:",
            font=("Segoe UI", 10, "bold"),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        what_lines = (
            "• Lê apenas o modelo de GPU, CPU, Placa-Mãe, RAM (Single/Dual Channel) e SSD.\n"
            "• Envia esses nomes técnicos para preencher automaticamente o formulário no navegador."
        )
        tk.Label(
            card_what,
            text=what_lines,
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            justify="left",
            wraplength=435,
            anchor="w",
        ).pack(fill="x")

        # Card: Por que é seguro
        card_safe = tk.Frame(
            container,
            bg=BG_CARD_LOW,
            highlightbackground="#1E3A5F",
            highlightthickness=1,
            padx=16,
            pady=12,
        )
        card_safe.pack(fill="x", pady=(0, 16))

        tk.Label(
            card_safe,
            text="Por que é seguro:",
            font=("Segoe UI", 10, "bold"),
            fg=SUCCESS,
            bg=BG_CARD_LOW,
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        safe_lines = (
            "✓ Somente leitura — não altera arquivos, configurações nem o Registro do Windows.\n"
            "✓ Não exige permissão de Administrador.\n"
            "✓ Não acessa documentos pessoais, senhas ou histórico do navegador.\n"
            "✓ Não instala nada em segundo plano e encerra ao abrir o site."
        )
        tk.Label(
            card_safe,
            text=safe_lines,
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD_LOW,
            justify="left",
            wraplength=435,
            anchor="w",
        ).pack(fill="x")

        # Área de status e progresso
        self.status_label = tk.Label(
            container,
            text="Aguardando sua autorização para iniciar.",
            font=("Consolas", 9),
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            anchor="w",
            wraplength=470,
            justify="left",
        )
        self.status_label.pack(fill="x", pady=(0, 6))

        self.progress = ttk.Progressbar(
            container,
            style="Blue.Horizontal.TProgressbar",
            orient="horizontal",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.pack(fill="x", pady=(0, 16))

        # Botões
        btn_row = tk.Frame(container, bg=BG_SURFACE)
        btn_row.pack(fill="x", side="bottom")

        self.btn_cancel = tk.Button(
            btn_row,
            text="Cancelar",
            command=self.root.destroy,
            font=("Segoe UI", 10),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            activebackground=BORDER,
            activeforeground=TEXT_PRIMARY,
            relief="flat",
            padx=16,
            pady=9,
            cursor="hand2",
        )
        self.btn_cancel.pack(side="left")

        self.btn_start = tk.Button(
            btn_row,
            text="Autorizar e Escanear Meu PC",
            command=self.start_scan,
            font=("Segoe UI", 10, "bold"),
            fg="#0B0E14",
            bg=ACCENT,
            activebackground=ACCENT_HOVER,
            activeforeground="#0B0E14",
            relief="flat",
            padx=20,
            pady=9,
            cursor="hand2",
        )
        self.btn_start.pack(side="right")

    def _set_status(self, text: str, value: int | None = None, color: str = TEXT_MUTED):
        def _update():
            self.status_label.config(text=text, fg=color)
            if value is not None:
                self.progress["value"] = value
        self.root.after(0, _update)

    def start_scan(self):
        self.btn_start.config(state="disabled", text="Escaneando...")
        self.btn_cancel.config(state="disabled")
        threading.Thread(target=self._run_scan_worker, daemon=True).start()

    def _run_scan_worker(self):
        try:
            hw = collect_hardware(lambda msg, pct: self._set_status(msg, pct, TEXT_PRIMARY))
            self._set_status("Conectando ao Can I Tune It e casando peças...", 95, TEXT_PRIMARY)
            resolved = resolve_on_server(hw)

            query = urllib.parse.urlencode({"scan": json.dumps(resolved, separators=(",", ":"))})
            self.target_url = f"{API_BASE}/?{query}"

            gpu_txt = resolved.get("gpu_label") or "GPU detectada"
            cpu_txt = resolved.get("cpu_label") or "CPU opcional"
            total_ram = resolved.get("ram_sticks", 1) * resolved.get("ram_stick_gb", 8)
            ch_txt = "Dual" if resolved.get("is_dual_channel") else "Single"

            self._set_status(
                f"Concluído: {gpu_txt} · {cpu_txt} · {total_ram}GB ({ch_txt}). Abrindo navegador...",
                100,
                SUCCESS,
            )
            webbrowser.open(self.target_url)

            def _finish_ok():
                self.btn_cancel.config(state="normal", text="Fechar")
                self.btn_start.config(
                    state="normal",
                    text="Abrir no Navegador Novamente",
                    command=lambda: webbrowser.open(self.target_url),
                )
            self.root.after(0, _finish_ok)

        except Exception as exc:
            self._set_status(
                f"Erro: não foi possível concluir ({exc}). Verifique se o servidor está rodando em {API_BASE}.",
                0,
                ERROR,
            )

            def _finish_err():
                self.btn_cancel.config(state="normal", text="Fechar")
                self.btn_start.config(state="normal", text="Tentar Novamente")
            self.root.after(0, _finish_err)


def main():
    root = tk.Tk()
    ScannerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
