window.RigStore = {
  KEY: "can_i_tune_it_rig_v1",

  defaults() {
    return {
      gpu_id: null,
      gpu_label: "",
      cpu_id: null,
      cpu_label: "",
      motherboard_id: null,
      motherboard_label: "",
      motherboard_socket: null,
      motherboard_slots: null,
      ram_type: "DDR4",
      ram_sticks: 2,
      ram_stick_gb: 8,
      is_dual_channel: true,
      has_ssd: true,
      is_laptop: false,
      game_slug: "red-dead-redemption-2",
      game_title: "Red Dead Redemption 2",
    };
  },

  load() {
    try {
      const raw = localStorage.getItem(this.KEY);
      return raw ? { ...this.defaults(), ...JSON.parse(raw) } : this.defaults();
    } catch {
      return this.defaults();
    }
  },

  save(rig) {
    localStorage.setItem(this.KEY, JSON.stringify(rig));
  },

  applyUrlScan() {
    const params = new URLSearchParams(window.location.search);
    const rawScan = params.get("scan");
    if (!rawScan) return { imported: false, rawDetected: null };

    try {
      const parsed = JSON.parse(rawScan);
      const current = this.load();
      const merged = {
        ...current,
        gpu_id: parsed.gpu_id ?? current.gpu_id,
        gpu_label: parsed.gpu_label || current.gpu_label,
        cpu_id: parsed.cpu_id ?? null,
        cpu_label: parsed.cpu_label || "",
        motherboard_id: parsed.motherboard_id ?? null,
        motherboard_label: parsed.motherboard_label || "",
        motherboard_socket: parsed.motherboard_socket || null,
        motherboard_slots: parsed.motherboard_slots || null,
        ram_type: ["DDR3", "DDR4", "DDR5"].includes(parsed.ram_type) ? parsed.ram_type : current.ram_type,
        ram_sticks: parsed.ram_sticks || current.ram_sticks,
        ram_stick_gb: parsed.ram_stick_gb || current.ram_stick_gb,
        is_dual_channel: typeof parsed.is_dual_channel === "boolean" ? parsed.is_dual_channel : current.is_dual_channel,
        has_ssd: typeof parsed.has_ssd === "boolean" ? parsed.has_ssd : current.has_ssd,
        is_laptop: typeof parsed.is_laptop === "boolean" ? parsed.is_laptop : current.is_laptop,
      };
      this.save(merged);

      // Remove o payload da barra de endereço sem recarregar a página
      params.delete("scan");
      const cleanQuery = params.toString();
      const cleanUrl = window.location.pathname + (cleanQuery ? `?${cleanQuery}` : "");
      window.history.replaceState({}, document.title, cleanUrl);

      return { imported: true, rawDetected: parsed.raw_detected || null };
    } catch {
      return { imported: false, rawDetected: null };
    }
  },

  formatSummary(rig) {
    if (!rig.gpu_label) return "Meu PC: Não definido";
    const gpuShort = rig.gpu_label
      .replace("NVIDIA GeForce ", "")
      .replace("AMD Radeon ", "")
      .replace("GeForce ", "")
      .replace("Radeon ", "");
    const total = rig.ram_sticks * rig.ram_stick_gb;
    const ch = rig.is_dual_channel ? "Dual" : "Single";
    return `${gpuShort} · ${total}GB ${rig.ram_type} (${ch})`;
  },
};

window.debounce = (fn, ms = 220) => {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
};
