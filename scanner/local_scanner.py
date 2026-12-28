import ctypes
import json
import locale
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk
import urllib.error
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
WARNING = "#F59E0B"
ERROR = "#FF5449"

STRINGS = {
    "pt": {
        "window_title": "Can I Tune It — Scanner de Hardware",
        "subtitle": "Autorização para leitura local de hardware",
        "what_title": "O que este utilitário faz:",
        "what_body": (
            "• Lê apenas GPU, CPU, Placa-Mãe, RAM (Single/Dual Channel) e SSD.\n"
            "• Envia esses nomes técnicos para preencher automaticamente o site."
        ),
        "safe_title": "Por que é seguro:",
        "safe_body": (
            "✓ Somente leitura — não altera arquivos nem o Registro do Windows.\n"
            "✓ Não exige permissão de Administrador e não instala nada.\n"
            "✓ Não acessa documentos pessoais, senhas ou histórico do navegador."
        ),
        "results_title": "Peças detectadas:",
        "results_placeholder": "Clique em escanear para ver o resumo detalhado do seu PC aqui.",
        "status_idle": "Aguardando sua autorização para iniciar.",
        "status_ps": "1/2 · Lendo GPU, CPU, Placa-Mãe, RAM e SSD...",
        "status_parse": "2/2 · Organizando informações coletadas...",
        "status_server": "Conectando ao Can I Tune It e casando peças...",
        "status_done": "Concluído! Abrindo seu setup no navegador...",
        "status_done_warn": "Concluído com avisos (itens em amarelo podem ser ajustados no site).",
        "btn_cancel": "Cancelar",
        "btn_close": "Fechar",
        "btn_start": "Autorizar e Escanear Meu PC",
        "btn_scanning": "Escaneando...",
        "btn_reopen": "Abrir no Navegador Novamente",
        "btn_retry": "Tentar Novamente",
        "lbl_gpu": "GPU",
        "lbl_cpu": "CPU",
        "lbl_mobo": "Placa-Mãe",
        "lbl_ram": "RAM",
        "lbl_storage": "Disco",
        "not_matched": "Não casou no banco (bruto: {raw})",
        "not_detected": "Não detectado",
        "laptop_mobo_skip": "Notebook (placa-mãe ignorada)",
        "dual": "Dual Channel",
        "single": "Single Channel",
        "ssd": "SSD detectado",
        "hdd": "HDD (sem SSD detectado)",
        "err_timeout_ps": "A leitura local demorou mais do que o esperado. Tente novamente.",
        "err_no_ps": "PowerShell não encontrado neste sistema Windows.",
        "err_empty_ps": "O Windows não retornou os dados de hardware. Tente novamente.",
        "err_parse_ps": "Não foi possível interpretar os dados de hardware do Windows.",
        "err_http_5xx": "Servidor temporariamente indisponível (HTTP {code}). Tente em instantes.",
        "err_http_proxy": "Conexão bloqueada pelo proxy ou firewall da rede (HTTP {code}).",
        "err_http_other": "Servidor recusou a solicitação (HTTP {code}). Atualize o scanner no site.",
        "err_ssl": "Falha TLS/SSL (verifique proxy corporativo, antivírus HTTPS ou relógio do Windows).",
        "err_timeout_net": "Tempo esgotado ao conectar ao Can I Tune It. Verifique sua internet.",
        "err_dns": "Sem conexão com a internet ou falha de DNS ao acessar canituneit.com.br.",
        "err_net": "Não foi possível conectar ao servidor. Verifique conexão, VPN ou firewall.",
        "err_json": "Resposta inválida do servidor (possível portal de Wi-Fi ou proxy).",
    },
    "en": {
        "window_title": "Can I Tune It — Hardware Scanner",
        "subtitle": "Authorization for local hardware detection",
        "what_title": "What this utility does:",
        "what_body": (
            "• Reads only GPU, CPU, Motherboard, RAM (Single/Dual Channel), and SSD.\n"
            "• Sends those technical model names to auto-fill your rig in the browser."
        ),
        "safe_title": "Why it is safe:",
        "safe_body": (
            "✓ Read-only — never modifies files or the Windows Registry.\n"
            "✓ No Administrator privileges required and nothing runs in the background.\n"
            "✓ Never accesses personal files, passwords, or browser history."
        ),
        "results_title": "Detected hardware:",
        "results_placeholder": "Click scan to view a detailed summary of your PC here.",
        "status_idle": "Waiting for your authorization to start.",
        "status_ps": "1/2 · Reading GPU, CPU, Motherboard, RAM, and SSD...",
        "status_parse": "2/2 · Organizing collected hardware data...",
        "status_server": "Connecting to Can I Tune It and matching parts...",
        "status_done": "Done! Opening your setup in the browser...",
        "status_done_warn": "Done with warnings (yellow items can be picked manually on the site).",
        "btn_cancel": "Cancel",
        "btn_close": "Close",
        "btn_start": "Authorize & Scan My PC",
        "btn_scanning": "Scanning...",
        "btn_reopen": "Open in Browser Again",
        "btn_retry": "Try Again",
        "lbl_gpu": "GPU",
        "lbl_cpu": "CPU",
        "lbl_mobo": "Motherboard",
        "lbl_ram": "RAM",
        "lbl_storage": "Storage",
        "not_matched": "Not matched in DB (raw: {raw})",
        "not_detected": "Not detected",
        "laptop_mobo_skip": "Laptop (desktop motherboard skipped)",
        "dual": "Dual Channel",
        "single": "Single Channel",
        "ssd": "SSD detected",
        "hdd": "HDD (no SSD detected)",
        "err_timeout_ps": "Local hardware scan timed out. Please try again.",
        "err_no_ps": "PowerShell was not found on this Windows system.",
        "err_empty_ps": "Windows returned no hardware data. Please try again.",
        "err_parse_ps": "Could not parse the hardware data returned by Windows.",
        "err_http_5xx": "Can I Tune It server is temporarily unavailable (HTTP {code}).",
        "err_http_proxy": "Connection blocked by network proxy or firewall (HTTP {code}).",
        "err_http_other": "Server rejected the request (HTTP {code}). Try updating the scanner.",
        "err_ssl": "TLS/SSL verification failed (check corporate proxy, HTTPS antivirus, or clock).",
        "err_timeout_net": "Connection to Can I Tune It timed out. Check your internet.",
        "err_dns": "No internet connection or DNS error reaching canituneit.com.br.",
        "err_net": "Could not reach the server. Check your internet, VPN, or firewall.",
        "err_json": "Invalid server response (possible captive Wi-Fi portal or proxy).",
    },
}

# Script único: coleta tudo de uma vez (mais rápido e menos falso positivo)
PS_COLLECT_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$gpus = @(try {
    Get-CimInstance Win32_VideoController |
        Select-Object Name, AdapterRAM, PNPDeviceID
} catch { @() })

$cpu = try {
    Get-CimInstance Win32_Processor |
        Select-Object -First 1 Name, NumberOfCores, MaxClockSpeed
} catch { $null }

$mobo = try {
    Get-CimInstance Win32_BaseBoard |
        Select-Object -First 1 Manufacturer, Product
} catch { $null }

$ram = @(try {
    Get-CimInstance Win32_PhysicalMemory |
        Select-Object Capacity, Speed, SMBIOSMemoryType, MemoryType, DeviceLocator, BankLabel
} catch { @() })

$cs = try {
    Get-CimInstance Win32_ComputerSystem |
        Select-Object -First 1 TotalPhysicalMemory
} catch { $null }

$disks = @(try {
    Get-PhysicalDisk |
        Select-Object MediaType, BusType
} catch { @() })

$chassis = @(try {
    (Get-CimInstance Win32_SystemEnclosure).ChassisTypes
} catch { @() })

[PSCustomObject]@{
    gpus      = $gpus
    cpu       = $cpu
    mobo      = $mobo
    ram       = $ram
    total_mem = if ($cs) { $cs.TotalPhysicalMemory } else { $null }
    disks     = $disks
    chassis   = $chassis
} | ConvertTo-Json -Compress -Depth 4
"""


class ScannerNetworkError(Exception):
    """Erro de rede já localizado para o usuário."""


def detect_system_lang() -> str:
    try:
        if os.name == "nt":
            lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            # 0x0016 = primary language Portuguese (PT-BR = 0x0416, PT-PT = 0x0816)
            if (lcid & 0x3FF) == 0x16:
                return "pt"
            return "en"
    except Exception:
        pass
    loc = (locale.getlocale()[0] or "").lower()
    return "pt" if loc.startswith("pt") else "en"


def resource_path(filename: str) -> str | None:
    candidates = []
    if getattr(sys, "_MEIPASS", None):
        candidates.append(os.path.join(sys._MEIPASS, filename))
    base_dir = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(base_dir, filename))
    candidates.append(os.path.join(os.getcwd(), "scanner", filename))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def enable_dark_titlebar(root: tk.Tk) -> None:
    if os.name != "nt":
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        value = ctypes.c_int(1)
        # 20 = Windows 11 / Win10 20H1+, 19 = Win10 builds anteriores
        for attr in (20, 19):
            res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
            )
            if res == 0:
                break
    except Exception:
        pass


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def run_single_ps_snapshot(t) -> dict:
    full_cmd = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        PS_COLLECT_SCRIPT,
    ]
    try:
        res = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(t("err_timeout_ps"))
    except FileNotFoundError:
        raise RuntimeError(t("err_no_ps"))

    raw = (res.stdout or "").strip()
    if not raw:
        raise RuntimeError(t("err_empty_ps"))

    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise RuntimeError(t("err_parse_ps"))

    try:
        return json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        raise RuntimeError(t("err_parse_ps"))


def _parse_gpus(raw_gpus) -> list[str]:
    names = []
    for g in _as_list(raw_gpus):
        if not isinstance(g, dict):
            continue
        name = str(g.get("Name") or "").strip()
        if name and not any(k in name.lower() for k in VIRTUAL_GPU_KEYWORDS):
            names.append(name)
    return names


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


def _parse_motherboard(raw_mobo) -> str:
    if not isinstance(raw_mobo, dict):
        return ""
    brand = _clean_mobo_manufacturer(str(raw_mobo.get("Manufacturer") or ""))
    product = str(raw_mobo.get("Product") or "").strip()
    if any(p in product.lower() for p in OEM_PLACEHOLDERS):
        product = ""
    if not product:
        return ""
    if brand and product.lower().startswith(brand.lower()):
        return product
    return f"{brand} {product}".strip()


def _extract_ram_channel(stick: dict) -> str | None:
    """Extrai o canal de memória (A/B/C/D) quando informado pelo fabricante."""
    text = f"{stick.get('BankLabel') or ''} {stick.get('DeviceLocator') or ''}".upper()

    # Ex.: "CHANNEL A", "CHANNEL B", "CH A", "CHA"
    m = re.search(r"\bCH(?:ANNEL)?[\s_-]*([A-D])\b", text)
    if m:
        return m.group(1)

    # Ex.: "DIMM_A1", "DIMM B2", "A1", "B2"
    m = re.search(r"(?:DIMM|SLOT|P0_CHANNEL)[\s_-]*([A-D])[0-9]\b", text)
    if m:
        return m.group(1)

    m = re.search(r"\b([A-D])[12]\b", text)
    if m:
        return m.group(1)

    return None


def _parse_ram(raw_ram, total_mem_bytes, is_laptop: bool) -> dict:
    sticks = [s for s in _as_list(raw_ram) if isinstance(s, dict)]

    capacities_gb = []
    for s in sticks:
        cap = s.get("Capacity")
        if cap:
            try:
                capacities_gb.append(max(1, round(int(cap) / (1024**3))))
            except (TypeError, ValueError):
                pass

    sticks_total_gb = sum(capacities_gb)
    os_total_gb = 0
    if total_mem_bytes:
        try:
            # TotalPhysicalMemory costuma ser um pouco menor (ex.: 15.8GB para 16GB)
            raw_gb = int(total_mem_bytes) / (1024**3)
            for std in (4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 64, 96, 128):
                if abs(raw_gb - std) <= max(0.8, std * 0.08):
                    os_total_gb = std
                    break
            if not os_total_gb:
                os_total_gb = max(2, round(raw_gb))
        except (TypeError, ValueError):
            os_total_gb = 0

    # Detecta RAM soldada não listada no Win32_PhysicalMemory ou configurações assimétricas
    count = len(capacities_gb)
    if os_total_gb > sticks_total_gb + 1:
        # Ex.: notebook com 8GB soldados (ocultos no WMI) + 1 pente de 8GB ou 16GB
        total_gb = os_total_gb
        if count == 0:
            count = 2 if (is_laptop and total_gb >= 8) else 1
        elif count == 1:
            count = 2
    else:
        total_gb = sticks_total_gb or os_total_gb or 8
        count = max(1, count)

    normalized_sticks = 4 if count >= 4 else (2 if count >= 2 else 1)
    stick_gb = max(2, round(total_gb / normalized_sticks))

    smbios_map = {
        24: "DDR3",
        26: "DDR4",
        30: "DDR4",  # LPDDR4
        34: "DDR5",
        35: "DDR5",  # LPDDR5
    }
    raw_type = 26
    if sticks:
        raw_type = sticks[0].get("SMBIOSMemoryType") or sticks[0].get("MemoryType") or 26
    try:
        ram_type = smbios_map.get(int(raw_type), "DDR4")
    except (TypeError, ValueError):
        ram_type = "DDR4"

    # Detecção real de Dual Channel
    if normalized_sticks < 2:
        is_dual_channel = False
    elif is_laptop:
        is_dual_channel = True
    else:
        channels = {ch for s in sticks if (ch := _extract_ram_channel(s))}
        if channels:
            # 2 pentes em DIMM_A1 e DIMM_A2 -> len(channels) == 1 -> Single Channel!
            is_dual_channel = len(channels) >= 2
        else:
            locators = {
                f"{s.get('BankLabel') or ''}|{s.get('DeviceLocator') or ''}"
                for s in sticks
            }
            is_dual_channel = len(locators) >= 2

    return {
        "sticks": normalized_sticks,
        "stick_gb": stick_gb,
        "total_gb": total_gb,
        "ram_type": ram_type,
        "is_dual_channel": is_dual_channel,
        "asymmetric": len(set(capacities_gb)) > 1,
        "stick_list": capacities_gb,
    }


def _parse_storage_and_chassis(raw_disks, raw_chassis) -> dict:
    disks = [d for d in _as_list(raw_disks) if isinstance(d, dict)]
    has_ssd = True
    if disks:
        has_ssd = any(
            str(d.get("MediaType")) in ("4", "SSD") or str(d.get("BusType")) == "NVMe"
            for d in disks
        )

    laptop_codes = {8, 9, 10, 14, 30, 31, 32}
    is_laptop = any(
        int(t) in laptop_codes
        for t in _as_list(raw_chassis)
        if str(t).isdigit()
    )

    return {"has_ssd": has_ssd, "is_laptop": is_laptop}


def collect_hardware(on_progress, t) -> dict:
    on_progress(t("status_ps"), 35)
    snapshot = run_single_ps_snapshot(t)

    on_progress(t("status_parse"), 70)
    gpu_names = _parse_gpus(snapshot.get("gpus"))
    cpu = snapshot.get("cpu") if isinstance(snapshot.get("cpu"), dict) else {}
    mobo_name = _parse_motherboard(snapshot.get("mobo"))
    env = _parse_storage_and_chassis(snapshot.get("disks"), snapshot.get("chassis"))
    ram = _parse_ram(snapshot.get("ram"), snapshot.get("total_mem"), is_laptop=env["is_laptop"])

    return {
        "gpu_candidates": gpu_names,
        "cpu_name": str(cpu.get("Name") or "").strip(),
        "motherboard_name": "" if env["is_laptop"] else mobo_name,
        "ram_type": ram["ram_type"],
        "ram_sticks": ram["sticks"],
        "ram_stick_gb": ram["stick_gb"],
        "is_dual_channel": ram["is_dual_channel"],
        "has_ssd": env["has_ssd"],
        "is_laptop": env["is_laptop"],
        "_local_ram_meta": ram,
        "_raw_mobo_before_skip": mobo_name,
    }


def resolve_on_server(payload: dict, t) -> dict:
    wire_payload = {k: v for k, v in payload.items() if not k.startswith("_")}
    req = urllib.request.Request(
        f"{API_BASE}/api/scanner/resolve",
        data=json.dumps(wire_payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "CanITuneIt-Scanner/1.2",
        },
        method="POST",
    )

    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )

    try:
        with opener.open(req, timeout=18) as resp:
            return json.loads(resp.read().decode("utf-8"))

    except urllib.error.HTTPError as exc:
        if exc.code >= 500:
            raise ScannerNetworkError(t("err_http_5xx", code=exc.code))
        if exc.code in (403, 407):
            raise ScannerNetworkError(t("err_http_proxy", code=exc.code))
        raise ScannerNetworkError(t("err_http_other", code=exc.code))

    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, ssl.SSLError):
            raise ScannerNetworkError(t("err_ssl"))
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise ScannerNetworkError(t("err_timeout_net"))
        if isinstance(reason, socket.gaierror):
            raise ScannerNetworkError(t("err_dns"))
        raise ScannerNetworkError(t("err_net"))

    except (TimeoutError, socket.timeout):
        raise ScannerNetworkError(t("err_timeout_net"))

    except ssl.SSLError:
        raise ScannerNetworkError(t("err_ssl"))

    except json.JSONDecodeError:
        raise ScannerNetworkError(t("err_json"))


class ScannerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.lang = detect_system_lang()
        self.target_url: str | None = None
        self.last_hw: dict | None = None
        self.last_resolved: dict | None = None
        self.scan_state = "idle"  # idle | scanning | done | error

        self.root.geometry("550x650")
        self.root.resizable(False, False)
        self.root.configure(bg=BG_SURFACE)

        icon_file = resource_path("scanner.ico")
        if icon_file:
            try:
                self.root.iconbitmap(icon_file)
            except Exception:
                pass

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

        self._build_ui()
        self._apply_language()
        enable_dark_titlebar(self.root)

    def t(self, key: str, **kwargs) -> str:
        text = STRINGS[self.lang].get(key, key)
        return text.format(**kwargs) if kwargs else text

    def _toggle_lang(self):
        self.lang = "en" if self.lang == "pt" else "pt"
        self._apply_language()
        if self.last_hw and self.last_resolved:
            self._render_results(self.last_hw, self.last_resolved)

    def _build_ui(self):
        container = tk.Frame(self.root, bg=BG_SURFACE, padx=24, pady=20)
        container.pack(fill="both", expand=True)

        # Cabeçalho + Botão PT/EN
        header = tk.Frame(container, bg=BG_SURFACE)
        header.pack(fill="x")

        title_col = tk.Frame(header, bg=BG_SURFACE)
        title_col.pack(side="left", fill="x", expand=True)

        tk.Label(
            title_col,
            text="Can I Tune It?",
            font=("Segoe UI", 16, "bold"),
            fg=TEXT_PRIMARY,
            bg=BG_SURFACE,
            anchor="w",
        ).pack(fill="x")

        self.lbl_subtitle = tk.Label(
            title_col,
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            anchor="w",
        )
        self.lbl_subtitle.pack(fill="x", pady=(1, 10))

        self.btn_lang = tk.Button(
            header,
            command=self._toggle_lang,
            font=("Consolas", 9, "bold"),
            fg=TEXT_PRIMARY,
            bg=BG_CARD,
            activebackground=BORDER,
            activeforeground=TEXT_PRIMARY,
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.btn_lang.pack(side="right", anchor="n")

        # Card: O que será lido
        card_what = tk.Frame(
            container,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=14,
            pady=10,
        )
        card_what.pack(fill="x", pady=(0, 10))

        self.lbl_what_title = tk.Label(
            card_what, font=("Segoe UI", 9, "bold"), fg=TEXT_PRIMARY, bg=BG_CARD, anchor="w"
        )
        self.lbl_what_title.pack(fill="x", pady=(0, 4))

        self.lbl_what_body = tk.Label(
            card_what,
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            justify="left",
            wraplength=470,
            anchor="w",
        )
        self.lbl_what_body.pack(fill="x")

        # Card: Por que é seguro
        card_safe = tk.Frame(
            container,
            bg=BG_CARD_LOW,
            highlightbackground="#1E3A5F",
            highlightthickness=1,
            padx=14,
            pady=10,
        )
        card_safe.pack(fill="x", pady=(0, 10))

        self.lbl_safe_title = tk.Label(
            card_safe, font=("Segoe UI", 9, "bold"), fg=SUCCESS, bg=BG_CARD_LOW, anchor="w"
        )
        self.lbl_safe_title.pack(fill="x", pady=(0, 4))

        self.lbl_safe_body = tk.Label(
            card_safe,
            font=("Segoe UI", 9),
            fg=TEXT_MUTED,
            bg=BG_CARD_LOW,
            justify="left",
            wraplength=470,
            anchor="w",
        )
        self.lbl_safe_body.pack(fill="x")

        # Card: Resumo detalhado das peças detectadas
        card_res = tk.Frame(
            container,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=14,
            pady=10,
        )
        card_res.pack(fill="x", pady=(0, 12))

        self.lbl_res_title = tk.Label(
            card_res, font=("Segoe UI", 9, "bold"), fg=TEXT_PRIMARY, bg=BG_CARD, anchor="w"
        )
        self.lbl_res_title.pack(fill="x", pady=(0, 6))

        self.results_frame = tk.Frame(card_res, bg=BG_CARD)
        self.results_frame.pack(fill="x")

        self.lbl_res_placeholder = tk.Label(
            self.results_frame,
            font=("Consolas", 8),
            fg=TEXT_MUTED,
            bg=BG_CARD,
            anchor="w",
            justify="left",
            wraplength=470,
        )
        self.lbl_res_placeholder.pack(fill="x")

        # Status + barra de progresso
        self.status_label = tk.Label(
            container,
            font=("Consolas", 9),
            fg=TEXT_MUTED,
            bg=BG_SURFACE,
            anchor="w",
            wraplength=495,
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
        self.progress.pack(fill="x", pady=(0, 14))

        # Botões
        btn_row = tk.Frame(container, bg=BG_SURFACE)
        btn_row.pack(fill="x", side="bottom")

        self.btn_cancel = tk.Button(
            btn_row,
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

    def _apply_language(self):
        self.root.title(self.t("window_title"))
        self.btn_lang.config(text="PT / EN" if self.lang == "pt" else "EN / PT")
        self.lbl_subtitle.config(text=self.t("subtitle"))
        self.lbl_what_title.config(text=self.t("what_title"))
        self.lbl_what_body.config(text=self.t("what_body"))
        self.lbl_safe_title.config(text=self.t("safe_title"))
        self.lbl_safe_body.config(text=self.t("safe_body"))
        self.lbl_res_title.config(text=self.t("results_title"))

        if not self.last_resolved and self.lbl_res_placeholder.winfo_exists():
            self.lbl_res_placeholder.config(text=self.t("results_placeholder"))

        if self.scan_state == "idle":
            self.status_label.config(text=self.t("status_idle"), fg=TEXT_MUTED)
            self.btn_cancel.config(text=self.t("btn_cancel"))
            self.btn_start.config(text=self.t("btn_start"))
        elif self.scan_state == "scanning":
            self.btn_start.config(text=self.t("btn_scanning"))
        elif self.scan_state == "done":
            self.btn_cancel.config(text=self.t("btn_close"))
            self.btn_start.config(text=self.t("btn_reopen"))
        elif self.scan_state == "error":
            self.btn_cancel.config(text=self.t("btn_close"))
            self.btn_start.config(text=self.t("btn_retry"))

    def _render_results(self, hw: dict, resolved: dict):
        for w in self.results_frame.winfo_children():
            w.destroy()

        rows = []

        # GPU
        if resolved.get("gpu_id"):
            rows.append((self.t("lbl_gpu"), resolved.get("gpu_label"), SUCCESS))
        else:
            raw_gpu = ", ".join(hw.get("gpu_candidates") or []) or self.t("not_detected")
            rows.append((self.t("lbl_gpu"), self.t("not_matched", raw=raw_gpu), WARNING))

        # CPU
        if resolved.get("cpu_id"):
            rows.append((self.t("lbl_cpu"), resolved.get("cpu_label"), SUCCESS))
        else:
            raw_cpu = hw.get("cpu_name") or self.t("not_detected")
            rows.append((self.t("lbl_cpu"), self.t("not_matched", raw=raw_cpu), WARNING))

        # Placa-Mãe
        if resolved.get("is_laptop"):
            rows.append((self.t("lbl_mobo"), self.t("laptop_mobo_skip"), TEXT_MUTED))
        elif resolved.get("motherboard_id"):
            rows.append((self.t("lbl_mobo"), resolved.get("motherboard_label"), SUCCESS))
        else:
            raw_mobo = hw.get("motherboard_name") or self.t("not_detected")
            rows.append((self.t("lbl_mobo"), self.t("not_matched", raw=raw_mobo), WARNING))

        # RAM
        ram_meta = hw.get("_local_ram_meta") or {}
        total_ram = ram_meta.get("total_gb") or (
            resolved.get("ram_sticks", 1) * resolved.get("ram_stick_gb", 8)
        )
        ch_txt = self.t("dual") if resolved.get("is_dual_channel") else self.t("single")
        if ram_meta.get("asymmetric") and ram_meta.get("stick_list"):
            sticks_detail = "+".join(f"{g}GB" for g in ram_meta["stick_list"])
            ram_txt = f"{total_ram}GB ({sticks_detail}) {resolved.get('ram_type', 'DDR4')} · {ch_txt}"
        else:
            ram_txt = (
                f"{total_ram}GB ({resolved.get('ram_sticks', 1)}x{resolved.get('ram_stick_gb', 8)}GB) "
                f"{resolved.get('ram_type', 'DDR4')} · {ch_txt}"
            )
        ram_color = SUCCESS if resolved.get("is_dual_channel") else WARNING
        rows.append((self.t("lbl_ram"), ram_txt, ram_color))

        # Storage
        st_txt = self.t("ssd") if resolved.get("has_ssd") else self.t("hdd")
        rows.append((self.t("lbl_storage"), st_txt, SUCCESS if resolved.get("has_ssd") else WARNING))

        for label, value, color in rows:
            line = tk.Frame(self.results_frame, bg=BG_CARD)
            line.pack(fill="x", pady=1)

            dot = "✓" if color == SUCCESS else ("!" if color == WARNING else "•")
            tk.Label(
                line, text=dot, font=("Consolas", 9, "bold"), fg=color, bg=BG_CARD, width=2
            ).pack(side="left", anchor="n")
            tk.Label(
                line,
                text=f"{label}:",
                font=("Consolas", 8, "bold"),
                fg=TEXT_MUTED,
                bg=BG_CARD,
                width=12,
                anchor="w",
            ).pack(side="left", anchor="n")
            tk.Label(
                line,
                text=value,
                font=("Consolas", 8),
                fg=color if color != TEXT_MUTED else TEXT_MUTED,
                bg=BG_CARD,
                anchor="w",
                justify="left",
                wraplength=345,
            ).pack(side="left", fill="x", expand=True)

    def _set_status(self, text: str, value: int | None = None, color: str = TEXT_MUTED):
        def _update():
            self.status_label.config(text=text, fg=color)
            if value is not None:
                self.progress["value"] = value
        self.root.after(0, _update)

    def start_scan(self):
        self.scan_state = "scanning"
        self.btn_start.config(state="disabled", text=self.t("btn_scanning"))
        self.btn_cancel.config(state="disabled")
        threading.Thread(target=self._run_scan_worker, daemon=True).start()

    def _run_scan_worker(self):
        try:
            hw = collect_hardware(lambda msg, pct: self._set_status(msg, pct, TEXT_PRIMARY), self.t)
            self._set_status(self.t("status_server"), 90, TEXT_PRIMARY)
            resolved = resolve_on_server(hw, self.t)

            self.last_hw = hw
            self.last_resolved = resolved

            query = urllib.parse.urlencode({"scan": json.dumps(resolved, separators=(",", ":"))})
            self.target_url = f"{API_BASE}/?{query}"

            has_warning = (not resolved.get("gpu_id")) or (not resolved.get("cpu_id"))
            done_msg = self.t("status_done_warn") if has_warning else self.t("status_done")
            done_color = WARNING if has_warning else SUCCESS

            def _finish_ok():
                self.scan_state = "done"
                self._render_results(hw, resolved)
                self.status_label.config(text=done_msg, fg=done_color)
                self.progress["value"] = 100
                self.btn_cancel.config(state="normal", text=self.t("btn_close"))
                self.btn_start.config(
                    state="normal",
                    text=self.t("btn_reopen"),
                    command=lambda: webbrowser.open(self.target_url),
                )

            self.root.after(0, _finish_ok)
            webbrowser.open(self.target_url)

        except ScannerNetworkError as exc:
            self._set_status(str(exc), 0, ERROR)
            self._reset_buttons_after_error()

        except Exception as exc:
            self._set_status(f"Erro: {exc}", 0, ERROR)
            self._reset_buttons_after_error()

    def _reset_buttons_after_error(self):
        def _finish_err():
            self.scan_state = "error"
            self.btn_cancel.config(state="normal", text=self.t("btn_close"))
            self.btn_start.config(
                state="normal", text=self.t("btn_retry"), command=self.start_scan
            )
        self.root.after(0, _finish_err)


def main():
    root = tk.Tk()
    ScannerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
