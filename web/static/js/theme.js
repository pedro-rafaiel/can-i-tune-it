(function () {
  const STORAGE_KEY = "can_i_tune_it_theme_v1";
  const THEMES = [
    { id: "dark", label: "Obsidian", accent: "#3B82F6", bg: "#0B0E14" },
    { id: "light", label: "Daylight", accent: "#2563EB", bg: "#F4F6FA" },
    { id: "crimson", label: "Crimson", accent: "#F43F5E", bg: "#0D090B" },
    { id: "emerald", label: "Emerald", accent: "#10B981", bg: "#070E0B" },
    { id: "amber", label: "Amber", accent: "#F59E0B", bg: "#0E0C09" },
  ];

  function getSavedTheme() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      return THEMES.some(t => t.id === saved) ? saved : "dark";
    } catch {
      return "dark";
    }
  }

  function applyTheme(id) {
    const valid = THEMES.some(t => t.id === id) ? id : "dark";
    document.documentElement.setAttribute("data-theme", valid);
    try {
      localStorage.setItem(STORAGE_KEY, valid);
    } catch {}
    updateMenuState(valid);
  }

  function updateMenuState(activeId) {
    const active = THEMES.find(t => t.id === activeId) || THEMES[0];
    const dot = document.getElementById("theme-active-dot");
    if (dot) dot.style.backgroundColor = active.accent;

    document.querySelectorAll("[data-theme-option]").forEach(btn => {
      const isSelected = btn.getAttribute("data-theme-option") === activeId;
      btn.classList.toggle("bg-electric-blue-muted", isSelected);
      btn.classList.toggle("text-on-electric-blue-muted", isSelected);
      btn.classList.toggle("text-on-surface", !isSelected);
    });
  }

  // Aplica o tema antes da pintura inicial
  applyTheme(getSavedTheme());

  function mountSwitcher() {
    const host =
      document.getElementById("nav-right-slot") ||
      document.querySelector("header .justify-self-end");
    if (!host || document.getElementById("theme-switcher-wrap")) return;

    host.classList.add("flex", "items-center", "gap-2");

    const wrap = document.createElement("div");
    wrap.id = "theme-switcher-wrap";
    wrap.className = "relative shrink-0";
    wrap.innerHTML = `
      <button id="btn-theme-toggle" type="button" title="Alterar tema de cores"
        class="inline-flex items-center gap-1.5 px-2.5 h-8 rounded-full bg-surface-container border border-outline-variant text-on-surface-variant hover:text-on-surface hover:border-electric-blue transition-colors">
        <span id="theme-active-dot" class="w-2.5 h-2.5 rounded-full"></span>
        <span class="material-symbols-outlined text-[16px]">palette</span>
      </button>
      <div id="theme-dropdown"
        class="hidden absolute right-0 top-full mt-2 w-44 rounded-xl bg-surface-container-high border border-outline-variant p-1.5 shadow-2xl z-50">
        <div class="px-2.5 py-1 text-[10px] font-mono uppercase tracking-wider text-on-surface-variant">Tema de Cores</div>
        ${THEMES.map(t => `
          <button type="button" data-theme-option="${t.id}"
            class="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg text-xs font-medium hover:bg-surface-container-highest transition-colors">
            <span class="flex items-center gap-2">
              <span class="w-3.5 h-3.5 rounded-full border border-outline-variant inline-block" style="background: linear-gradient(135deg, ${t.bg} 50%, ${t.accent} 50%);"></span>
              <span>${t.label}</span>
            </span>
          </button>
        `).join("")}
      </div>
    `;

    const langSwitcher = document.getElementById("citi-lang-switcher");
    if (langSwitcher && langSwitcher.parentElement === host) {
      langSwitcher.after(wrap);
    } else {
      host.insertBefore(wrap, host.firstChild);
    }

    const btn = document.getElementById("btn-theme-toggle");
    const menu = document.getElementById("theme-dropdown");

    btn.addEventListener("click", e => {
      e.stopPropagation();
      menu.classList.toggle("hidden");
    });

    menu.addEventListener("click", e => {
      const opt = e.target.closest("[data-theme-option]");
      if (!opt) return;
      applyTheme(opt.getAttribute("data-theme-option"));
      menu.classList.add("hidden");
    });

    document.addEventListener("click", e => {
      if (!wrap.contains(e.target)) menu.classList.add("hidden");
    });

    updateMenuState(getSavedTheme());
  }

  window.ThemeStore = { apply: applyTheme, current: getSavedTheme, list: THEMES, mount: mountSwitcher };
  document.addEventListener("DOMContentLoaded", mountSwitcher);
})();
