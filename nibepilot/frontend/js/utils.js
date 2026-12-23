/* NibePilot Shared State, Security Escaping & API Utilities */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  NP.resolveTheme = function resolveTheme(pref) {
    if (pref === "light" || pref === "dark") return pref;
    try {
      if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
        return "dark";
      }
      if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
        return "light";
      }
    } catch (_e) {
      // Fallback below
    }
    return "dark";
  };

  const _savedThemePref = localStorage.getItem("nibepilot_theme");
  const _initialThemePref =
    _savedThemePref === "light" || _savedThemePref === "dark" || _savedThemePref === "auto"
      ? _savedThemePref
      : "auto";

  NP.state = {
    lang: "sv",
    themePreference: _initialThemePref,
    theme: NP.resolveTheme(_initialThemePref),
    muteAutoPopups: localStorage.getItem("nibepilot_mute_popups") === "1",
    activeTab: "overview",
    chartView: "36h",
    historyHours: 24,
    dailyHistoryDays: 90,
    dailyHistory: { days: [], summary: {} },
    // v1.9.25: panels below the main chart; degree minutes opt-in.
    historySeries: {
      supply_temp_s1: true,
      calc_supply_s1: true,
      return_temp: true,
      offset_s1: true,
      outdoor_temp: true,
      degree_minutes: false,
      heater_power: true,
      price_bg: true,
    },
    logFilter: "all",
    entitySearchQuery: "",
    openAdvSections: {},
    hasUnsavedFormEdits: false,
    savedConfigSnapshot: null,
    config: null,
    configDefaults: null,
    pumpModels: { models: [], registers: {} },
    connectionProfiles: {},
    haInfo: {},
    telemetry: {},
    evaluation: {},
    stats24h: {},
    periodStats: null,
    configWarnings: [],
    mappingProfile: null,
    logs: [],
    history: [],
    entitiesCatalog: [],
  };

  const HTML_ESCAPE_MAP = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  };

  NP.escapeHtml = function escapeHtml(val) {
    if (val === null || val === undefined) return "";
    return String(val).replace(/[&<>"']/g, (ch) => HTML_ESCAPE_MAP[ch]);
  };

  NP.deepClone = function deepClone(obj) {
    return obj ? JSON.parse(JSON.stringify(obj)) : obj;
  };

  NP.t = function t(key) {
    const dict = window.NIBEPILOT_I18N[NP.state.lang] || window.NIBEPILOT_I18N.sv;
    return dict[key] || key;
  };

  NP.fmt = function fmt(val, digits = 1, suffix = "") {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Number(val).toFixed(digits) + suffix;
  };

  NP.hwModeName = function hwModeName(modeOrCode) {
    const t = NP.t;
    const map = {
      0: t("hw_mode_blocked"),
      1: t("hw_mode_economy"),
      2: t("hw_mode_normal"),
      3: t("hw_mode_luxury"),
      blocked: t("hw_mode_blocked"),
      economy: t("hw_mode_economy"),
      normal: t("hw_mode_normal"),
      luxury: t("hw_mode_luxury"),
    };
    return map[modeOrCode] || String(modeOrCode);
  };

  NP.isHwControllable = function isHwControllable() {
    const hw = NP.state.evaluation && NP.state.evaluation.hotwater;
    if (hw && typeof hw.controllable === "boolean") return hw.controllable;
    const mp = NP.state.mappingProfile;
    if (mp && typeof mp.hotwater_controllable === "boolean") return mp.hotwater_controllable;
    return true;
  };

  NP.updateSaveBarVisibility = function updateSaveBarVisibility() {
    const bar = document.getElementById("saveBar");
    if (!bar) return;
    bar.style.display = NP.state.hasUnsavedFormEdits ? "flex" : "none";
  };

  NP.markDirty = function markDirty(isDirty) {
    NP.state.hasUnsavedFormEdits = Boolean(isDirty);
    NP.updateSaveBarVisibility();
  };

  NP.showToast = function showToast(msg) {
    const el = document.getElementById("toastMsg");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    setTimeout(() => el.classList.remove("show"), 2600);
  };

  function resolveApiUrl(path) {
    const clean = String(path || "").replace(/^\//, "");
    const baseEl = document.querySelector("base[href]");
    if (baseEl && baseEl.href) {
      return new URL(`api/${clean}`, baseEl.href).toString();
    }
    const loc = window.location;
    let dirPath = loc.pathname || "/";
    if (!dirPath.endsWith("/")) {
      if (/\.[a-z0-9]+$/i.test(dirPath)) {
        dirPath = dirPath.slice(0, dirPath.lastIndexOf("/") + 1);
      } else {
        dirPath = `${dirPath}/`;
      }
    }
    return `${loc.origin}${dirPath}api/${clean}`;
  }

  NP.api = async function api(path, method = "GET", body = null) {
    const opts = { method, headers: { "Content-Type": "application/json" } };
    if (body !== null) opts.body = JSON.stringify(body);
    const res = await fetch(resolveApiUrl(path), opts);
    if (!res.ok) {
      let detail = "";
      try {
        const raw = await res.text();
        if (raw) {
          try {
            const j = JSON.parse(raw);
            detail = j && (j.error || j.message) ? String(j.error || j.message) : raw.slice(0, 160);
          } catch (_) {
            detail = raw.slice(0, 160);
          }
        }
      } catch (_) {}
      throw new Error(`HTTP ${res.status}${detail ? `: ${detail}` : ""}`);
    }
    const data = await res.json();
    // P2-1 (review, v1.9.13): a POST route answers 200 + cycle_error
    // when the config was saved but the control cycle then failed
    // (backend _safe_run_cycle). Without this the user saw "saved/OK"
    // although control never ran. Surface it as a toast on every POST
    // caller (config save included); the detail stays in the console
    // and in the returned payload for callers that want it.
    if (method !== "GET" && data && data.cycle_error) {
      try {
        if (typeof NP.showToast === "function") NP.showToast(NP.t("cycle_error_toast"));
      } catch (_) {}
      try {
        console.warn("Control cycle failed after save:", data.cycle_error);
      } catch (_) {}
    }
    return data;
  };

  NP.guessCompressorType = function guessCompressorType(modelName) {
    const m = (modelName || "").toLowerCase();
    if (/f1145|f1245|f1345|f370|f470/.test(m)) return "on_off";
    if (/f1155|f1255|f1355|f730|f750|f2040|f2120|s1155|s1156|s1255|s1256|s735|s2125|smo\s*s?40|vvm\s*s/.test(m)) return "inverter";
    return null;
  };

  NP.getPumpModelSpec = function getPumpModelSpec(modelId) {
    const models = (NP.state.pumpModels && NP.state.pumpModels.models) || [];
    const key = String(modelId || "").trim().toLowerCase();
    return models.find((m) => m.id === key) || null;
  };

  NP.getEffectivePumpSeries = function getEffectivePumpSeries(prof) {
    const p = prof || (NP.state.config && NP.state.config.pump_profile) || {};
    const spec = NP.getPumpModelSpec(p.model_id);
    if (spec && spec.id !== "custom" && spec.series) return spec.series;
    if (p.pump_series === "f_series" || p.pump_series === "s_series") return p.pump_series;
    const mname = String(p.model_name || "").toLowerCase();
    if (/(?:^|[^a-z0-9])s\s*(?:320|325|500|735|1155|1156|1255|1256|2125|40)(?:[^0-9]|$)|smo\s*s\s*40|vvm\s*s/.test(mname)) return "s_series";
    if (/(?:^|[^a-z0-9])f\s*(?:370|470|730|750|1145|1155|1245|1255|1345|1355|2040|2120)(?:[^0-9]|$)/.test(mname)) return "f_series";
    return "auto";
  };

  NP.getActiveConnectionProfile = function getActiveConnectionProfile(prof) {
    const p = prof || (NP.state.config && NP.state.config.pump_profile) || {};
    const conn = String(p.connection_type || "").trim().toLowerCase();
    const effSeries = NP.getEffectivePumpSeries(p);
    const rawCs = Number(p.climate_systems);
    const climateSystems =
      p.climate_systems !== null &&
      p.climate_systems !== undefined &&
      typeof p.climate_systems !== "boolean" &&
      String(p.climate_systems).trim() !== "" &&
      Number.isInteger(rawCs) &&
      rawCs >= 1 &&
      rawCs <= 4
        ? rawCs
        : null;
    const profiles = NP.state.connectionProfiles || {};
    const def = profiles[conn] || null;
    if (conn !== "nibegw" && conn !== "modbus_tcp" && conn !== "myuplink") {
      return {
        id: "unknown",
        connection_type: conn || "auto",
        effective_series: effSeries,
        climate_systems: climateSystems,
        verified: false,
        reason: "unknown_connection_type",
        supports_hw_period: false,
        writable_keys: [],
      };
    }
    const supported =
      (def && Array.isArray(def.supported_series) && def.supported_series) ||
      (conn === "nibegw" ? ["f_series"] : conn === "modbus_tcp" ? ["s_series"] : ["f_series", "s_series"]);
    if (supported.length === 1 && effSeries !== supported[0]) {
      return {
        id: "unknown",
        connection_type: conn,
        effective_series: effSeries,
        climate_systems: climateSystems,
        verified: false,
        reason: effSeries === "f_series" || effSeries === "s_series" ? "series_connection_mismatch" : "unknown_pump_series",
        supports_hw_period: false,
        writable_keys: [],
      };
    }
    if ((effSeries === "f_series" || effSeries === "s_series") && !supported.includes(effSeries)) {
      return {
        id: "unknown",
        connection_type: conn,
        effective_series: effSeries,
        climate_systems: climateSystems,
        verified: false,
        reason: "series_connection_mismatch",
        supports_hw_period: false,
        writable_keys: [],
      };
    }
    return {
      id: conn,
      connection_type: conn,
      effective_series: effSeries,
      climate_systems: climateSystems,
      verified: true,
      reason: "",
      supports_hw_period: def ? Boolean(def.supports_hw_period) : conn === "nibegw",
      writable_keys: (def && Array.isArray(def.writable_keys) && def.writable_keys) || [],
    };
  };

  NP.getRegisterHint = function getRegisterHint(key, series, connType, modelId) {
    const regs = (NP.state.pumpModels && NP.state.pumpModels.registers) || {};
    const ct = String(connType || "").trim().toLowerCase();
    // v1.9.38 (#61): a few NibeGW registers differ per model (F730/F750 GP1 = 43181).
    const perModel = (NP.state.pumpModels && NP.state.pumpModels.model_registers) || {};
    const mid = String(modelId || "").trim().toLowerCase();
    if ((ct === "nibegw" || ct === "modbus_tcp") && perModel[mid] && perModel[mid][key]) return perModel[mid][key];
    if (ct === "nibegw" || ct === "modbus_tcp" || ct === "myuplink") {
      return (regs[ct] && regs[ct][key]) || "";
    }
    return "";
  };

  NP.nibeSupplyAtOutdoor = function nibeSupplyAtOutdoor(outdoorC, slope, offset, minSup, maxSup) {
    const raw = 20.0 + (20.0 - outdoorC) * (slope * 0.115) + offset * (slope / 10.0 + 1.0);
    return Math.max(minSup, Math.min(maxSup, raw));
  };

  NP.RECOMMENDATIONS = {
    pump_operating_mode: {
      recommended: "auto",
      modes: {
        auto: { cls: "green", sv: "Auto", en: "Auto" },
        manual: { cls: "amber", sv: "Manuellt", en: "Manual", note_sv: "pumpen stoppar inte värmen själv", note_en: "pump does not stop heating automatically" },
        add_heat_only: { cls: "red", sv: "Endast tillsats", en: "Aux heater only", note_sv: "elpatronen värmer hela huset", note_en: "electric heater heats the whole house" },
      },
    },
    heater_guard_enabled: {
      recommended: false,
      modes: {
        false: { cls: "green", sv: "Av", en: "Off" },
        true: { cls: "amber", sv: "På", en: "On", note_sv: "kan hålla tillbaka värmen när det är kallt", note_en: "can hold back heat when it is cold" },
      },
    },
    heat_stop_alert_enabled: {
      recommended: true,
      modes: {
        true: { cls: "green", sv: "På", en: "On" },
        false: { cls: "amber", sv: "Av", en: "Off", note_sv: "du får inget besked", note_en: "you will not be notified" },
      },
    },
    myuplink_smart_price: {
      recommended: false,
      modes: {
        false: { cls: "green", sv: "Av", en: "Off" },
        true: { cls: "red", sv: "På", en: "On", note_sv: "två system styr samtidigt", note_en: "two systems are in control" },
      },
    },
  };

  NP.getRecommendation = function getRecommendation(settingKey, value, lang) {
    const isEn = (lang || NP.state.lang) === "en";
    const def = NP.RECOMMENDATIONS[settingKey];
    if (!def) return { cls: "", badge: "", sub: "" };
    const recMeta = def.modes[String(def.recommended)] || {};
    const recLbl = isEn ? recMeta.en : recMeta.sv;
    const mode = value === null || value === undefined || value === "" ? null : def.modes[String(value)];
    if (!mode) {
      return {
        cls: "",
        badge: "",
        sub: isEn ? `${recLbl} is recommended` : `${recLbl} rekommenderas`,
      };
    }
    const lbl = isEn ? mode.en : mode.sv;
    if (String(value) === String(def.recommended)) {
      return {
        cls: "green",
        badge: isEn ? `${lbl} · recommended` : `${lbl} · rekommenderas`,
        sub: "",
      };
    }
    if (mode.cls === "red") {
      return {
        cls: "red",
        badge: isEn ? `${lbl} · not recommended` : `${lbl} · rekommenderas inte`,
        sub: isEn ? (mode.note_en || `${recLbl} is recommended`) : (mode.note_sv || `${recLbl} rekommenderas`),
      };
    }
    return {
      cls: "amber",
      badge: lbl,
      sub: isEn ? `${recLbl} is recommended` : `${recLbl} rekommenderas`,
    };
  };

  NP.getPriceTone = function getPriceTone(level, hasPrice) {
    if (!hasPrice) return "";
    const code = String(level || "").toUpperCase();
    if (code === "VERY_CHEAP" || code === "CHEAP") return "green";
    if (code === "VERY_EXPENSIVE" || code === "EXPENSIVE") return "red";
    return "";
  };

  NP.getOffsetDisplay = function getOffsetDisplay(val, kind, lang, opts = {}) {
    const isEn = (lang || NP.state.lang) === "en";
    const digits = opts.digits !== undefined ? opts.digits : 2;
    const enabled = opts.enabled !== false;
    if (kind === "price" && !enabled) {
      return {
        text: "0 K",
        cls: "",
        sub: isEn ? "Price control off" : "Elprisstyrning av",
      };
    }
    const n = Number(val);
    if (val === null || val === undefined || !Number.isFinite(n)) {
      return { text: "–", cls: "", sub: "" };
    }
    const factor = Math.pow(10, digits);
    const rounded = Math.round(n * factor) / factor;
    if (rounded === 0) {
      return {
        text: "0 K",
        cls: "",
        sub: isEn ? "No change" : "Ingen ändring",
      };
    }
    const numTxt = `${rounded > 0 ? "+" : "\u2212"}${Math.abs(rounded).toFixed(digits)}`;
    const text = `${isEn ? numTxt : numTxt.replace(".", ",")} K`;
    if (kind === "price") {
      return {
        text,
        cls: rounded > 0 ? "green" : "red",
        sub: rounded > 0
          ? (isEn ? "Heating extra" : "Värmer extra")
          : (isEn ? "Saving at high price" : "Sparar vid dyrt pris"),
      };
    }
    return {
      text,
      cls: "",
      sub: rounded > 0
        ? (isEn ? "Raising heat" : "Höjer värmen")
        : (isEn ? "Lowering heat" : "Sänker värmen"),
    };
  };

  NP.openFeatureHelp = function openFeatureHelp(helpKey, toggleState = null, savedImmediately = false) {
    const state = NP.state;
    const t = NP.t;
    const dict =
      (window.NIBEPILOT_HELP && window.NIBEPILOT_HELP[state.lang]) ||
      (window.NIBEPILOT_HELP && window.NIBEPILOT_HELP.sv) ||
      {};
    const info = dict[helpKey];
    if (!info) return;

    const pill = document.getElementById("helpPopupStatePill");
    if (toggleState === true) {
      pill.style.display = "inline-block";
      pill.className = "info-state-pill info-state-on";
      pill.textContent = savedImmediately ? "✓ " + t("badge_active") : "✓ " + t("state_turned_on");
    } else if (toggleState === false) {
      pill.style.display = "inline-block";
      pill.className = "info-state-pill info-state-off";
      pill.textContent = savedImmediately ? "○ " + t("badge_off") : "○ " + t("state_turned_off");
    } else {
      pill.style.display = "inline-block";
      pill.className = "info-state-pill info-state-on";
      pill.textContent = "ℹ " + t("state_info_only");
    }

    document.getElementById("helpPopupTitle").textContent = info.title || "";
    document.getElementById("helpPopupDesc").textContent = info.what || "";

    const effectEl = document.getElementById("helpPopupEffectBox");
    const effectText = toggleState === false ? info.off || info.on || "" : info.on || "";
    effectEl.style.display = effectText ? "block" : "none";
    effectEl.textContent = effectText;

    const tipEl = document.getElementById("helpPopupTipBox");
    tipEl.style.display = info.tip ? "block" : "none";
    tipEl.textContent = info.tip || "";

    document.getElementById("chkMuteAutoPopups").checked = state.muteAutoPopups;
    document.getElementById("helpPopupModal").classList.add("open");
  };
})();
