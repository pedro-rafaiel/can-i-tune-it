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
