(() => {
  const STORAGE_KEY = "citi_lang";

  const DICTS = {
    pt: {
      "nav.catalog": "Catálogo de Jogos",
      "nav.setup": "Configurar PC",
      "nav.report": "Relatório",
      "nav.about": "Sobre nós",
      "rig.not_set": "Meu PC: Não definido",

      "home.subtitle": "Verifique se roda antes de comprar seu jogo — veja FPS estimado, configurações ideais e upgrades compatíveis para não jogar dinheiro fora.",
      "home.download_scanner": "Baixar Scanner Local (.exe)",
      "home.scanner_hint": "Use o scanner ou digite suas peças abaixo",
      "home.gpu_label": "Placa de Vídeo (GPU)",
      "home.gpu_placeholder": "Digite 3060, RX 7600, Iris Xe...",
      "home.cpu_label": "Processador (CPU — opcional)",
      "home.cpu_placeholder": "Digite 5600, i7-13700, 12400F...",
      "home.toggle_mobo": "Adicionar Placa-Mãe (opcional — melhora checagem de slots, PCIe e upgrades)",
      "home.clear_mobo": "Remover placa-mãe",
      "home.mobo_label": "Placa-Mãe (Motherboard)",
      "home.mobo_placeholder": "Ex: B550M, B450M Steel Legend, A520M, Z790...",
      "home.mobo_specs": "Especificações detectadas:",
      "home.mobo_socket": "Socket",
      "home.mobo_slots": "slots de RAM",
      "home.ram_title": "Memória RAM & Dual Channel",
      "home.ram_gen": "Geração",
      "home.ram_sticks": "Quantos pentes?",
      "home.ram_stick_1": "1 pente",
      "home.ram_stick_2": "2 pentes",
      "home.ram_stick_4": "4 pentes",
      "home.ram_stick_size": "Tamanho de cada pente",
      "home.ram_slots": "Slots populados:",
      "home.ram_dual_chk": "Dual Channel ativo?",
      "home.dual_active": "Dual Channel Ativo",
      "home.single_active": "Single Channel",
      "home.ssd": "Jogo em SSD",
      "home.laptop": "Notebook",
      "home.game_label": "Jogo alvo (Base Local + Steam ao vivo)",
      "home.game_placeholder": "Digite qualquer jogo da Steam (ex: Hogwarts, Witcher 3)...",
      "home.analyze": "Analisar Desempenho & Abrir Relatório",
      "home.scanner_applied_gpu": "Scanner Local aplicado:",
      "home.scanner_applied_check": "Scanner Local aplicado (confira sua GPU na busca)",
      "home.alert_gpu": "Selecione uma GPU na lista de busca (ex: digite 3060) ou use o Scanner Local.",
      "home.alert_game": "Pesquise e selecione um jogo antes de analisar.",

      "about.badge": "Sobre nós",
      "about.title": "Por que criamos o Can I Tune It?",
      "about.p1_before": "Quem joga no PC sabe o quanto é difícil ter certeza se aquele jogo vai rodar bem no próprio setup. Mesmo quando as especificações aparecem na loja, fica a dúvida real: ",
      "about.p1_strong": "será que ele roda mesmo? Com quais configurações?",
      "about.p1_after": " Muitas vezes o jogo abre, mas entrega engasgos, queda de frametime, falta de VRAM ou exige ajustes que ninguém resume de forma direta.",
      "about.p2": "A nossa motivação é simples: ajudar você a checar antes de comprar. E se o seu PC ou notebook não rodar bem como está hoje, nós mostramos o que realmente faz diferença — seja ativar Dual Channel, colocar um SSD, ajustar opções gráficas específicas ou escolher um upgrade compatível — para você não jogar dinheiro fora.",
      "about.c1_title": "01 · Vai rodar mesmo?",
      "about.c1_desc": "Comparamos seu hardware com os requisitos e o tier de desempenho do jogo para estimar o FPS antes da compra.",
      "about.c2_title": "02 · Com quais ajustes?",
      "about.c2_desc": "Indicamos valores práticos para as opções do menu e upscaler, evitando horas de teste manual.",
      "about.c3_title": "03 · Sem jogar dinheiro fora",
      "about.c3_desc": "Apontamos gargalos reais e sugerimos apenas upgrades compatíveis com o seu setup para rodar bem.",
      "about.cta_primary": "Testar Meu PC Agora",
      "about.cta_secondary": "Explorar Catálogo",

      "games.page_title": "Can I Tune It — Catálogo de Jogos",
      "games.search_placeholder": "Buscar no catálogo ou qualquer jogo da Steam...",
      "games.filter_all": "Todos",
      "games.filter_60plus": "60+ FPS",
      "games.filter_30plus": "30+ FPS",
      "games.filter_lowend": "PC Modesto",
      "games.sort_fps": "Maior FPS",
      "games.sort_title": "Ordem Alfabética",
      "games.banner_prefix": "FPS calculado ao vivo para:",
      "games.banner_empty": "Nenhum PC configurado (configure na aba Configurar PC para ver FPS real)",
      "games.change_pc": "Trocar PC",
      "games.steam_heading": "Resultados ao vivo da Steam (clique para importar e testar)",
      "games.title": "O que roda no meu PC?",
      "games.count": "Exibindo {count} jogos no banco",
      "games.config_pc": "Configurar PC",
      "games.see_settings": "Ver configurações",

      "report.page_title": "Can I Tune It — Relatório de Desempenho",
      "report.need_setup": "Configure uma GPU e um jogo na tela inicial para gerar o relatório.",
      "report.go_setup": "Ir para Configurar PC",
      "report.active_rig": "Hardware analisado:",
      "report.change_pc": "Trocar PC",
      "report.fps_est": "FPS estimado",
      "report.bottlenecks": "Gargalos & Diagnóstico",
      "report.no_bottlenecks": "Nenhum gargalo crítico detectado para este setup.",
      "report.settings_title": "Ajustes Recomendados no Menu",
      "report.upgrades_title": "Upgrades Compatíveis para Rodar Melhor",
      "report.no_upgrades": "Seu setup atual já atende bem este jogo sem upgrades obrigatórios.",
      "report.buy_link": "Ver opção compatível",
    },
    en: {
      "nav.catalog": "Game Catalog",
      "nav.setup": "PC Setup",
      "nav.report": "Report",
      "nav.about": "About Us",
      "rig.not_set": "My PC: Not set",

      "home.subtitle": "Check if it runs before buying your game — see estimated FPS, recommended settings, and compatible upgrades so you don't waste money.",
      "home.download_scanner": "Download Local Scanner (.exe)",
      "home.scanner_hint": "Run the scanner or type your parts below",
      "home.gpu_label": "Graphics Card (GPU)",
      "home.gpu_placeholder": "Type 3060, RX 7600, Iris Xe...",
      "home.cpu_label": "Processor (CPU — optional)",
      "home.cpu_placeholder": "Type 5600, i7-13700, 12400F...",
      "home.toggle_mobo": "Add Motherboard (optional — improves slot, PCIe, and upgrade checks)",
      "home.clear_mobo": "Remove motherboard",
      "home.mobo_label": "Motherboard",
      "home.mobo_placeholder": "Ex: B550M, B450M Steel Legend, A520M, Z790...",
      "home.mobo_specs": "Detected specs:",
      "home.mobo_socket": "Socket",
      "home.mobo_slots": "RAM slots",
      "home.ram_title": "System RAM & Dual Channel",
      "home.ram_gen": "Generation",
      "home.ram_sticks": "How many sticks?",
      "home.ram_stick_1": "1 stick",
      "home.ram_stick_2": "2 sticks",
      "home.ram_stick_4": "4 sticks",
      "home.ram_stick_size": "Capacity per stick",
      "home.ram_slots": "Populated slots:",
      "home.ram_dual_chk": "Dual Channel active?",
      "home.dual_active": "Dual Channel Active",
      "home.single_active": "Single Channel",
      "home.ssd": "Game on SSD",
      "home.laptop": "Laptop",
      "home.game_label": "Target game (Local DB + Live Steam)",
      "home.game_placeholder": "Type any Steam game (e.g. Hogwarts, Witcher 3)...",
      "home.analyze": "Analyze Performance & Open Report",
      "home.scanner_applied_gpu": "Local Scanner applied:",
      "home.scanner_applied_check": "Local Scanner applied (check your GPU in search)",
      "home.alert_gpu": "Select a GPU from the search list (e.g. type 3060) or use the Local Scanner.",
      "home.alert_game": "Search and select a game before analyzing.",

      "about.badge": "About Us",
      "about.title": "Why we built Can I Tune It?",
      "about.p1_before": "PC gamers know how hard it is to be sure a game will run well on their own rig. Even when store pages list system requirements, the real question remains: ",
      "about.p1_strong": "will it actually run? With which settings?",
      "about.p1_after": " Too often a game launches but stutters, drops frametimes, runs out of VRAM, or needs tweaks no one summarizes clearly.",
      "about.p2": "Our motivation is simple: help you check before you buy. And if your PC or laptop does not run it well as it stands today, we show what actually makes a difference — enabling Dual Channel, adding an SSD, tuning specific graphics options, or picking a compatible upgrade — so you do not waste money.",
      "about.c1_title": "01 · Will it really run?",
      "about.c1_desc": "We compare your hardware against game requirements and performance tiers to estimate FPS before you buy.",
      "about.c2_title": "02 · Which settings?",
      "about.c2_desc": "We suggest practical menu and upscaler values so you skip hours of trial and error.",
      "about.c3_title": "03 · No wasted money",
      "about.c3_desc": "We highlight real bottlenecks and suggest only compatible upgrades for your current setup.",
      "about.cta_primary": "Test My PC Now",
      "about.cta_secondary": "Browse Catalog",

      "games.page_title": "Can I Tune It — Game Catalog",
      "games.search_placeholder": "Search catalog or any Steam game...",
      "games.filter_all": "All",
      "games.filter_60plus": "60+ FPS",
      "games.filter_30plus": "30+ FPS",
      "games.filter_lowend": "Modest PC",
      "games.sort_fps": "Highest FPS",
      "games.sort_title": "Alphabetical",
      "games.banner_prefix": "Live FPS calculated for:",
      "games.banner_empty": "No PC configured (set it up in PC Setup to see real FPS)",
      "games.change_pc": "Change PC",
      "games.steam_heading": "Live Steam results (click to import and test)",
      "games.title": "What runs on my PC?",
      "games.count": "Showing {count} games in database",
      "games.config_pc": "Configure PC",
      "games.see_settings": "View settings",

      "report.page_title": "Can I Tune It — Performance Report",
      "report.need_setup": "Configure a GPU and a game on the home screen to generate the report.",
      "report.go_setup": "Go to PC Setup",
      "report.active_rig": "Analyzed hardware:",
      "report.change_pc": "Change PC",
      "report.fps_est": "Estimated FPS",
      "report.bottlenecks": "Bottlenecks & Diagnostics",
      "report.no_bottlenecks": "No critical bottlenecks detected for this setup.",
      "report.settings_title": "Recommended In-Game Settings",
      "report.upgrades_title": "Compatible Upgrades to Run Better",
      "report.no_upgrades": "Your current setup already runs this game well without mandatory upgrades.",
      "report.buy_link": "View compatible option",
    },
  };

  function getInitialLang() {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "pt" || saved === "en") return saved;
    return (navigator.language || "").toLowerCase().startsWith("pt") ? "pt" : "en";
  }

  let currentLang = getInitialLang();

  function t(key, params = {}) {
    let str = (DICTS[currentLang] && DICTS[currentLang][key]) || DICTS.pt[key] || key;
    Object.entries(params).forEach(([k, v]) => {
      str = str.replace(`{${k}}`, String(v));
    });
    return str;
  }

  function applyDOM() {
    document.documentElement.lang = currentLang === "en" ? "en" : "pt-BR";
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.getAttribute("data-i18n"));
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      el.setAttribute("placeholder", t(el.getAttribute("data-i18n-placeholder")));
    });
    document.querySelectorAll("[data-lang-btn]").forEach((btn) => {
      const active = btn.getAttribute("data-lang-btn") === currentLang;
      btn.setAttribute("aria-pressed", String(active));
      btn.classList.toggle("bg-electric-blue", active);
      btn.classList.toggle("text-on-electric-blue", active);
      btn.classList.toggle("text-on-surface-variant", !active);
    });
  }

  function setLang(lang) {
    if (lang !== "pt" && lang !== "en") return;
    currentLang = lang;
    localStorage.setItem(STORAGE_KEY, lang);
    applyDOM();
    window.dispatchEvent(new CustomEvent("citi:langchange", { detail: { lang } }));
  }

  function mountSwitcher() {
    if (document.getElementById("citi-lang-switcher")) return;
    const headerRight =
      document.getElementById("nav-right-slot") ||
      document.querySelector("header .justify-self-end");
    if (!headerRight) return;

    const wrap = document.createElement("div");
    wrap.id = "citi-lang-switcher";
    wrap.className = "inline-flex items-center rounded-full bg-surface-container border border-outline-variant p-0.5 font-mono text-[11px] shrink-0";
    wrap.innerHTML = `
      <button type="button" data-lang-btn="pt" class="px-2 py-1 rounded-full font-semibold transition-colors">PT</button>
      <button type="button" data-lang-btn="en" class="px-2 py-1 rounded-full font-semibold transition-colors">EN</button>
    `;
    wrap.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-lang-btn]");
      if (btn) setLang(btn.getAttribute("data-lang-btn"));
    });
    headerRight.prepend(wrap);
  }

  document.addEventListener("DOMContentLoaded", () => {
    mountSwitcher();
    applyDOM();
  });

  window.CitiI18n = { t, setLang, applyDOM, mountSwitcher, getLang: () => currentLang };
})();
