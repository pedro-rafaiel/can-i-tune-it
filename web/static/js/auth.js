(function () {
  let authState = { authenticated: false, user: null, providers: { discord: true, google: true } };
  let readyResolvers = [];
  let initialized = false;
  let onboardingAvatarBase64 = null;

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/"/g, "&quot;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function initials(name) {
    const parts = String(name || "U").trim().split(/\s+/);
    return (parts.length > 1 ? parts[0][0] + parts[1][0] : parts[0].slice(0, 2)).toUpperCase();
  }

  function ensureModal() {
    if (document.getElementById("citi-auth-modal")) return;

    const next = encodeURIComponent(window.location.pathname + window.location.search);
    const modal = document.createElement("div");
    modal.id = "citi-auth-modal";
    modal.className = "hidden fixed inset-0 z-50 flex items-center justify-center p-4";
    modal.innerHTML = `
      <div id="citi-auth-backdrop" class="fixed inset-0 bg-surface/75 backdrop-blur-md"></div>
      <section role="dialog" aria-modal="true" aria-labelledby="citi-auth-title"
        class="relative z-10 w-full max-w-[400px] rounded-2xl bg-surface-container border border-outline-variant p-6 shadow-2xl flex flex-col gap-5">
        <div class="flex justify-end">
          <button id="citi-auth-close" type="button" aria-label="Fechar modal"
            class="inline-flex items-center justify-center w-8 h-8 rounded-lg bg-surface-container-low border border-outline-variant text-on-surface-variant hover:text-on-surface hover:border-outline transition-colors">
            <span class="material-symbols-outlined text-[18px]">close</span>
          </button>
        </div>

        <header class="flex flex-col items-center text-center gap-2 -mt-2">
          <span class="w-11 h-11 rounded-xl bg-electric-blue-muted border border-electric-blue/35 inline-flex items-center justify-center text-electric-blue">
            <svg viewBox="0 0 24 24" class="w-6 h-6" fill="none" aria-hidden="true">
              <line x1="6.5" y1="4.5" x2="6.5" y2="19.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
              <rect x="4" y="12.5" width="5" height="3" rx="0.8" fill="currentColor"/>
              <line x1="12" y1="4.5" x2="12" y2="19.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
              <rect x="9.5" y="9.5" width="5" height="3" rx="0.8" fill="currentColor"/>
              <line x1="17.5" y1="4.5" x2="17.5" y2="19.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
              <rect x="15" y="7" width="5" height="3" rx="0.8" fill="currentColor"/>
            </svg>
          </span>
          <h2 id="citi-auth-title" class="text-xl font-semibold text-on-surface">Entrar na Comunidade</h2>
          <p class="text-sm text-on-surface-variant leading-relaxed">
            O login é totalmente opcional. Você continua simulando FPS e lendo o fórum sem conta — entre apenas para publicar, comentar ou votar.
          </p>
        </header>

        <div class="flex flex-col gap-3">
          <a id="citi-btn-discord" href="/api/auth/discord/login?next=${next}"
            class="w-full h-11 px-4 rounded-lg inline-flex items-center justify-center gap-2.5 text-sm font-medium text-white transition-colors"
            style="background-color:#5865F2;"
            onmouseover="this.style.backgroundColor='#4752C4'"
            onmouseout="this.style.backgroundColor='#5865F2'">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <path d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994.021-.041.001-.09-.041-.106a13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.928 1.793 8.18 1.793 12.061 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.028ZM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418Zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418Z"></path>
            </svg>
            <span>Continuar com Discord</span>
          </a>

          <a id="citi-btn-google" href="/api/auth/google/login?next=${next}"
            class="w-full h-11 px-4 rounded-lg bg-surface-container-high border border-outline-variant text-on-surface hover:bg-surface-container-highest hover:border-outline inline-flex items-center justify-center gap-2.5 text-sm font-medium transition-colors">
            <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
              <path fill="#4285F4" d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z"></path>
              <path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z"></path>
              <path fill="#FBBC05" d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z"></path>
              <path fill="#EA4335" d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z"></path>
            </svg>
            <span>Continuar com Google</span>
          </a>
        </div>

        <footer class="flex flex-col items-center text-center gap-3">
          <p class="text-xs text-on-surface-variant">
            Usamos apenas seu nome de usuário e avatar. Nenhuma senha é armazenada.
          </p>
          <button id="citi-auth-skip" type="button" class="text-xs font-medium text-on-electric-blue-muted hover:underline">
            Continuar apenas navegando
          </button>
        </footer>
      </section>
    `;
    document.body.appendChild(modal);

    const close = () => modal.classList.add("hidden");
    modal.querySelector("#citi-auth-backdrop").addEventListener("click", close);
    modal.querySelector("#citi-auth-close").addEventListener("click", close);
    modal.querySelector("#citi-auth-skip").addEventListener("click", close);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") close();
    });
  }

  function openModal() {
    ensureModal();
    const next = encodeURIComponent(window.location.pathname + window.location.search);
    const dBtn = document.getElementById("citi-btn-discord");
    const gBtn = document.getElementById("citi-btn-google");
    if (dBtn) dBtn.href = `/api/auth/discord/login?next=${next}`;
    if (gBtn) gBtn.href = `/api/auth/google/login?next=${next}`;
    document.getElementById("citi-auth-modal")?.classList.remove("hidden");
  }

  function closeModal() {
    document.getElementById("citi-auth-modal")?.classList.add("hidden");
  }

  function ensureOnboardingModal() {
    if (document.getElementById("citi-nick-modal")) return;

    const modal = document.createElement("div");
    modal.id = "citi-nick-modal";
    modal.className = "hidden fixed inset-0 z-[60] flex items-center justify-center p-4";
    modal.innerHTML = `
      <div class="fixed inset-0 bg-surface/85 backdrop-blur-md"></div>
      <form id="citi-nick-form" role="dialog" aria-modal="true" aria-labelledby="citi-nick-title"
        class="relative z-10 w-full max-w-[420px] rounded-2xl bg-surface-container border border-outline-variant p-6 shadow-2xl flex flex-col gap-4">
        <header class="flex flex-col items-center text-center gap-1.5">
          <div class="relative">
            <img id="citi-onb-avatar-img" src="" alt="" referrerpolicy="no-referrer"
              class="hidden w-16 h-16 rounded-full object-cover border-2 border-electric-blue">
            <span id="citi-onb-avatar-init"
              class="w-16 h-16 rounded-full bg-electric-blue-muted border-2 border-electric-blue inline-flex items-center justify-center font-mono text-lg text-on-electric-blue-muted">U</span>
            <label for="citi-onb-avatar-file" title="Alterar foto de perfil"
              class="cursor-pointer absolute -bottom-1 -right-1 w-7 h-7 rounded-full bg-electric-blue text-on-electric-blue border-2 border-surface-container inline-flex items-center justify-center hover:bg-electric-blue-hover transition-colors">
              <span class="material-symbols-outlined text-[15px]">photo_camera</span>
            </label>
            <input id="citi-onb-avatar-file" type="file" accept="image/jpeg,image/png,image/webp" class="hidden">
          </div>
          <h2 id="citi-nick-title" class="text-lg font-semibold text-on-surface mt-1">Escolha seu nick único</h2>
          <p class="text-xs text-on-surface-variant leading-relaxed">
            Esse será seu nome no fórum e no seu perfil. Você pode trocar depois quando quiser.
          </p>
        </header>

        <label class="flex flex-col gap-1.5">
          <span class="text-xs font-medium text-on-surface-variant">Seu nick *</span>
          <input id="citi-onb-nick" type="text" required minlength="3" maxlength="24" autocomplete="off"
            placeholder="Ex: MagusAkame, pedro_dev..."
            class="h-10 rounded-lg bg-surface-container-low border border-outline-variant px-3 font-mono text-sm text-on-surface placeholder:text-outline focus:border-electric-blue focus:ring-1 focus:ring-electric-blue">
          <span class="text-[11px] text-on-surface-variant">3 a 24 caracteres · letras, números, _, . ou - (sem espaços)</span>
        </label>

        <div id="citi-onb-error" class="hidden px-3 py-2 rounded-lg bg-error/10 border border-error/35 text-xs text-error"></div>

        <button id="citi-onb-submit" type="submit"
          class="w-full h-10 rounded-lg bg-electric-blue text-on-electric-blue text-sm font-semibold hover:bg-electric-blue-hover transition-colors">
          Salvar e Continuar
        </button>

        <button id="citi-onb-logout" type="button" class="text-xs text-on-surface-variant hover:text-error transition-colors">
          Sair da conta
        </button>
      </form>
    `;
    document.body.appendChild(modal);

    modal.querySelector("#citi-onb-logout").addEventListener("click", logout);

    modal.querySelector("#citi-onb-avatar-file").addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        onboardingAvatarBase64 = reader.result;
        const img = document.getElementById("citi-onb-avatar-img");
        const initEl = document.getElementById("citi-onb-avatar-init");
        img.src = onboardingAvatarBase64;
        img.classList.remove("hidden");
        initEl.classList.add("hidden");
      };
      reader.readAsDataURL(file);
    });

    modal.querySelector("#citi-nick-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const nickInput = document.getElementById("citi-onb-nick");
      const errBox = document.getElementById("citi-onb-error");
      const btn = document.getElementById("citi-onb-submit");
      const username = nickInput.value.trim();

      errBox.classList.add("hidden");
      btn.disabled = true;
      btn.textContent = "Salvando...";

      try {
        if (onboardingAvatarBase64) {
          const avRes = await fetch("/api/profile/avatar", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ image_data: onboardingAvatarBase64 }),
          });
          if (!avRes.ok) {
            const avErr = await avRes.json().catch(() => ({}));
            throw new Error(avErr.detail || "Erro ao enviar foto de perfil.");
          }
        }

        const res = await fetch("/api/profile/username", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || "Não foi possível salvar o nick.");

        onboardingAvatarBase64 = null;
        await refreshUser();
        modal.classList.add("hidden");
        if (window.location.pathname === "/profile") window.location.reload();
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      } finally {
        btn.disabled = false;
        btn.textContent = "Salvar e Continuar";
      }
    });
  }

  function openOnboardingModal() {
    ensureOnboardingModal();
    const u = authState.user;
    if (!u) return;

    const img = document.getElementById("citi-onb-avatar-img");
    const initEl = document.getElementById("citi-onb-avatar-init");
    if (u.avatar_url) {
      img.src = u.avatar_url;
      img.classList.remove("hidden");
      initEl.classList.add("hidden");
    } else {
      initEl.textContent = initials(u.username);
      initEl.classList.remove("hidden");
      img.classList.add("hidden");
    }

    const nickInput = document.getElementById("citi-onb-nick");
    nickInput.value = u.username || "";
    document.getElementById("citi-onb-error").classList.add("hidden");
    document.getElementById("citi-nick-modal").classList.remove("hidden");
    setTimeout(() => {
      nickInput.focus();
      nickInput.select();
    }, 50);
  }

  async function refreshUser() {
    try {
      const res = await fetch("/api/auth/me");
      if (res.ok) authState = await res.json();
    } catch {}
    renderNavbarSlot();
    window.dispatchEvent(new CustomEvent("citi:userupdated", { detail: authState }));
    return authState;
  }

  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" });
    window.location.reload();
  }

  function ensureLanguageToggle(container) {
    if (document.getElementById("citi-lang-toggle") || !window.CitiI18n) return;
    const current = (window.CitiI18n.getLang?.() || document.documentElement.lang || "pt")
      .toLowerCase()
      .startsWith("en")
      ? "en"
      : "pt";
    const wrap = document.createElement("div");
    wrap.id = "citi-lang-toggle";
    wrap.className =
      "inline-flex items-center rounded-full bg-surface-container border border-outline-variant p-0.5 text-[11px] font-mono shrink-0";
    wrap.innerHTML = `
      <button type="button" data-lang="pt" class="px-2 h-6 rounded-full transition-colors ${
        current === "pt"
          ? "bg-electric-blue text-on-electric-blue font-semibold"
          : "text-on-surface-variant hover:text-on-surface"
      }">PT</button>
      <button type="button" data-lang="en" class="px-2 h-6 rounded-full transition-colors ${
        current === "en"
          ? "bg-electric-blue text-on-electric-blue font-semibold"
          : "text-on-surface-variant hover:text-on-surface"
      }">EN</button>
    `;
    wrap.querySelectorAll("button[data-lang]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const lang = btn.dataset.lang;
        window.CitiI18n.setLang?.(lang);
        wrap.querySelectorAll("button[data-lang]").forEach((b) => {
          const active = b.dataset.lang === lang;
          b.className = `px-2 h-6 rounded-full transition-colors ${
            active
              ? "bg-electric-blue text-on-electric-blue font-semibold"
              : "text-on-surface-variant hover:text-on-surface"
          }`;
        });
      });
    });
    container.appendChild(wrap);
  }

  function ensureThemeButton(container) {
    if (document.getElementById("citi-theme-btn") || !window.CitiTheme) return;
    const btn = document.createElement("button");
    btn.id = "citi-theme-btn";
    btn.type = "button";
    btn.title = "Alternar tema";
    btn.setAttribute("aria-label", "Alternar tema");
    btn.className =
      "inline-flex items-center gap-1.5 px-2.5 h-8 rounded-full bg-surface-container border border-outline-variant text-on-surface-variant hover:text-on-surface hover:border-electric-blue transition-colors shrink-0";
    btn.innerHTML = `
      <span class="w-2.5 h-2.5 rounded-full bg-electric-blue shrink-0"></span>
      <span class="material-symbols-outlined text-[16px]">palette</span>
    `;
    btn.addEventListener("click", () => {
      if (typeof window.CitiTheme.cycle === "function") window.CitiTheme.cycle();
      else if (typeof window.CitiTheme.toggle === "function") window.CitiTheme.toggle();
      else if (typeof window.CitiTheme.openModal === "function") window.CitiTheme.openModal();
    });
    container.appendChild(btn);
  }

  function renderNavbarSlot() {
    const headerInner = document.querySelector("header > div");
    if (headerInner) {
      headerInner.classList.remove("max-w-6xl", "md:grid", "md:grid-cols-[1fr_auto_1fr]");
      headerInner.classList.add("max-w-7xl", "flex", "items-center", "justify-between", "gap-4");
    }

    const brandLink = document.querySelector("header > div > a");
    if (brandLink) {
      brandLink.classList.add("shrink-0", "whitespace-nowrap");
    }

    const navEl = document.querySelector("header nav");
    if (navEl) {
      navEl.classList.remove("gap-8");
      navEl.classList.add("gap-6", "whitespace-nowrap", "shrink-0");
      navEl.querySelectorAll("a").forEach((a) => a.classList.add("whitespace-nowrap"));
    }

    const rightContainer =
      document.querySelector("header .justify-self-end") ||
      document.querySelector("header > div > div:last-child");
    if (!rightContainer) return;
    rightContainer.classList.add("flex", "items-center", "gap-2", "shrink-0", "whitespace-nowrap");

    ensureLanguageToggle(rightContainer);
    ensureThemeButton(rightContainer);

    const rigPill =
      document.getElementById("nav-rig")?.closest("div") ||
      document.getElementById("my-rig-text")?.closest("div");
    if (rigPill && rigPill.parentElement !== rightContainer) {
      rightContainer.appendChild(rigPill);
    }

    const navRig = document.getElementById("nav-rig") || document.getElementById("my-rig-text");
    if (navRig) {
      navRig.style.whiteSpace = "nowrap";
      navRig.style.maxWidth = "190px";
      navRig.style.overflow = "hidden";
      navRig.style.textOverflow = "ellipsis";
      navRig.style.display = "inline-block";
      if (navRig.parentElement) {
        navRig.parentElement.style.flexShrink = "0";
        navRig.parentElement.style.whiteSpace = "nowrap";
      }
    }

    const bellWrap = document.getElementById("citi-notif-wrap");
    if (bellWrap && bellWrap.parentElement !== rightContainer) {
      rightContainer.appendChild(bellWrap);
    }

    let slot = document.getElementById("nav-auth-slot");
    if (!slot) {
      slot = document.createElement("div");
      slot.id = "nav-auth-slot";
      slot.className = "relative flex items-center shrink-0";
    }
    if (slot.parentElement !== rightContainer) {
      rightContainer.appendChild(slot);
    }

    if (!authState.authenticated || !authState.user) {
      slot.innerHTML = `
        <button id="nav-btn-login" type="button"
          class="inline-flex items-center justify-center px-3 h-8 rounded-lg bg-surface-container border border-outline-variant text-xs font-medium text-on-surface hover:bg-surface-container-high hover:border-electric-blue transition-colors whitespace-nowrap shrink-0">
          Entrar
        </button>
      `;
      slot.querySelector("#nav-btn-login").addEventListener("click", openModal);
      return;
    }

    const u = authState.user;
    const init = initials(u.username);
    const avatarHtml = u.avatar_url
      ? `<img src="${escapeHtml(u.avatar_url)}" alt="${escapeHtml(u.username)}" referrerpolicy="no-referrer"
           class="w-6 h-6 rounded-full object-cover border border-electric-blue/40 shrink-0"
           onerror="this.outerHTML='<span class=&quot;w-6 h-6 rounded-full bg-electric-blue-muted border border-electric-blue/40 inline-flex items-center justify-center font-mono text-[11px] text-on-electric-blue-muted shrink-0&quot;>${init}</span>'">`
      : `<span class="w-6 h-6 rounded-full bg-electric-blue-muted border border-electric-blue/40 inline-flex items-center justify-center font-mono text-[11px] text-on-electric-blue-muted shrink-0">${init}</span>`;

    slot.innerHTML = `
      <button id="nav-user-btn" type="button"
        class="inline-flex items-center gap-2 pl-1.5 pr-3 h-8 rounded-full bg-surface-container border border-electric-blue/60 hover:border-electric-blue transition-colors whitespace-nowrap shrink-0">
        ${avatarHtml}
        <span class="text-xs font-medium text-on-surface max-w-[110px] truncate">${escapeHtml(u.username)}</span>
      </button>
      <div id="nav-user-menu" class="hidden absolute right-0 top-10 z-40 w-44 rounded-xl bg-surface-container border border-outline-variant shadow-xl py-1.5 text-xs">
        <a href="/profile" class="flex items-center gap-2 px-3 py-2 text-on-surface hover:bg-surface-container-high transition-colors">
          <span class="material-symbols-outlined text-[16px] text-on-electric-blue-muted">person</span>
          <span>Meu Perfil</span>
        </a>
        <a href="/forum" class="flex items-center gap-2 px-3 py-2 text-on-surface hover:bg-surface-container-high transition-colors">
          <span class="material-symbols-outlined text-[16px] text-on-surface-variant">forum</span>
          <span>Fórum</span>
        </a>
        <div class="my-1 border-t border-outline-variant"></div>
        <button id="nav-btn-logout" type="button" class="w-full flex items-center gap-2 px-3 py-2 text-error hover:bg-surface-container-high transition-colors text-left">
          <span class="material-symbols-outlined text-[16px]">logout</span>
          <span>Sair</span>
        </button>
      </div>
    `;

    const btn = slot.querySelector("#nav-user-btn");
    const menu = slot.querySelector("#nav-user-menu");
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      menu.classList.toggle("hidden");
    });
    slot.querySelector("#nav-btn-logout").addEventListener("click", logout);
    document.addEventListener("click", () => menu.classList.add("hidden"));
  }

  async function init() {
    try {
      const res = await fetch("/api/auth/me");
      if (res.ok) authState = await res.json();
    } catch {}
    initialized = true;
    renderNavbarSlot();
    if (authState.authenticated && authState.user?.needs_nick_setup) {
      openOnboardingModal();
    }
    readyResolvers.forEach((fn) => fn(authState));
    readyResolvers = [];
    window.dispatchEvent(new CustomEvent("citi:authready", { detail: authState }));
  }

  window.CitiAuth = {
    getState: () => authState,
    getUser: () => authState.user,
    ready: () => (initialized ? Promise.resolve(authState) : new Promise((r) => readyResolvers.push(r))),
    refreshUser,
    openModal,
    closeModal,
    logout,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

// -------------------- SININHO DE NOTIFICAÇÕES NA NAVBAR --------------------
(() => {
  let notifOpen = false;
  let pollTimer = null;

  function esc(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/"/g, "&quot;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function timeAgoShort(iso) {
    if (!iso) return "";
    const s = Math.max(1, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
    if (s < 60) return "agora";
    if (s < 3600) return `${Math.floor(s / 60)}m`;
    if (s < 86400) return `${Math.floor(s / 3600)}h`;
    return `${Math.floor(s / 86400)}d`;
  }

  function iconForKind(kind) {
    if (kind === "promo_game") return { name: "sports_esports", cls: "text-success" };
    if (kind === "promo_hardware") return { name: "local_offer", cls: "text-success" };
    if (kind === "friend") return { name: "group", cls: "text-success" };
    if (kind === "follow") return { name: "person_add", cls: "text-on-electric-blue-muted" };
    if (kind === "profile_like" || kind === "spec_like") return { name: "favorite", cls: "text-error" };
    return { name: "chat_bubble", cls: "text-on-electric-blue-muted" };
  }

  function mountBell() {
    if (document.getElementById("citi-notif-wrap")) return;
    const container =
      document.querySelector("header .justify-self-end") ||
      document.getElementById("nav-rig")?.closest("div")?.parentElement ||
      document.querySelector("header > div > div:last-child");
    if (!container) return;

    const wrap = document.createElement("div");
    wrap.id = "citi-notif-wrap";
    wrap.className = "relative shrink-0";
    wrap.innerHTML = `
      <button id="citi-notif-btn" type="button" aria-label="Notificações"
        class="relative w-9 h-9 rounded-full bg-surface-container border border-outline-variant inline-flex items-center justify-center text-on-surface-variant hover:text-on-surface hover:border-electric-blue transition-colors">
        <span class="material-symbols-outlined text-[19px]">notifications</span>
        <span id="citi-notif-badge" class="hidden absolute -top-1 -right-1 min-w-[18px] h-[18px] px-1 rounded-full bg-error text-surface font-mono text-[10px] font-bold flex items-center justify-center tabular-nums">0</span>
      </button>

      <div id="citi-notif-panel" class="hidden absolute right-0 top-11 z-50 w-80 sm:w-96 rounded-2xl bg-surface-container border border-outline-variant shadow-2xl overflow-hidden flex-col">
        <div class="px-4 py-3 border-b border-outline-variant flex items-center justify-between gap-2 bg-surface-container-low">
          <span class="text-xs font-semibold text-on-surface">Notificações</span>
          <button id="citi-notif-readall" type="button" class="text-[11px] font-medium text-on-electric-blue-muted hover:underline">
            Marcar todas como lidas
          </button>
        </div>
        <div id="citi-notif-list" class="max-h-96 overflow-y-auto divide-y divide-outline-variant">
          <div class="p-5 text-center text-xs text-on-surface-variant">Carregando...</div>
        </div>
      </div>
    `;

    const authSlot = document.getElementById("nav-auth-slot") || container.lastElementChild;
    if (authSlot && authSlot.parentElement === container) {
      container.insertBefore(wrap, authSlot);
    } else {
      container.appendChild(wrap);
    }

    const btn = document.getElementById("citi-notif-btn");
    const panel = document.getElementById("citi-notif-panel");

    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      notifOpen = !notifOpen;
      panel.classList.toggle("hidden", !notifOpen);
      panel.classList.toggle("flex", notifOpen);
      if (notifOpen) refreshNotifications();
    });

    document.getElementById("citi-notif-readall").addEventListener("click", async () => {
      await fetch("/api/notifications/read-all", { method: "POST" });
      refreshNotifications();
    });

    document.addEventListener("click", (e) => {
      if (notifOpen && !wrap.contains(e.target)) {
        notifOpen = false;
        panel.classList.add("hidden");
        panel.classList.remove("flex");
      }
    });
  }

  async function refreshNotifications() {
    if (!window.CitiAuth?.getUser()) return;
    try {
      const res = await fetch("/api/notifications?limit=20");
      if (!res.ok) return;
      const data = await res.json();

      const badge = document.getElementById("citi-notif-badge");
      if (badge) {
        const n = Number(data.unread_count || 0);
        badge.textContent = n > 99 ? "99+" : String(n);
        badge.classList.toggle("hidden", n <= 0);
      }

      const list = document.getElementById("citi-notif-list");
      if (!list) return;

      const items = data.notifications || [];
      if (!items.length) {
        list.innerHTML = `<div class="p-6 text-center text-xs text-on-surface-variant">Nenhuma notificação por enquanto.</div>`;
        return;
      }

      list.innerHTML = items.map(n => {
        const ic = iconForKind(n.kind);
        const bgCls = n.is_read ? "bg-surface-container" : "bg-electric-blue-muted/25";
        return `
          <a href="${esc(n.link || '/forum')}" data-notif-id="${n.id}"
            class="citi-notif-item ${bgCls} hover:bg-surface-container-high px-4 py-3 flex items-start gap-3 transition-colors">
            <span class="material-symbols-outlined text-[18px] ${ic.cls} shrink-0 mt-0.5">${ic.name}</span>
            <div class="flex-1 min-w-0 flex flex-col gap-0.5">
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-semibold text-on-surface truncate">${esc(n.title)}</span>
                <span class="font-mono text-[10px] text-on-surface-variant shrink-0">${timeAgoShort(n.created_at)}</span>
              </div>
              ${n.body ? `<p class="text-[11px] text-on-surface-variant line-clamp-2">${esc(n.body)}</p>` : ""}
            </div>
            ${!n.is_read ? `<span class="w-2 h-2 rounded-full bg-electric-blue shrink-0 mt-1.5"></span>` : ""}
          </a>
        `;
      }).join("");

      list.querySelectorAll(".citi-notif-item").forEach(a => {
        a.addEventListener("click", () => {
          const id = a.dataset.notifId;
          if (id) navigator.sendBeacon?.(`/api/notifications/${id}/read`);
        });
      });
    } catch {}
  }

  function initNotifBell() {
    if (!window.CitiAuth?.getUser()) return;
    mountBell();
    refreshNotifications();
    if (!pollTimer) {
      pollTimer = setInterval(() => {
        if (document.visibilityState === "visible") refreshNotifications();
      }, 60000);
    }
  }

  window.addEventListener("citi:authready", (e) => {
    if (e.detail?.authenticated) setTimeout(initNotifBell, 50);
  });
})();
