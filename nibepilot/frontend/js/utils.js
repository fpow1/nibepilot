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
    historySeries: {
      supply_temp_s1: true,
      calc_supply_s1: true,
      return_temp: true,
      degree_minutes: true,
      outdoor_temp: false,
      offset_s1: false,
    },
    vvAiSeries: {
      cheap_selected: true,
      plan_temp_c: true,
      profile_drop_c: true,
      mode: true,
      rel_price: true,
    },
    logFilter: "all",
    entitySearchQuery: "",
    openAdvSections: {},
    hasUnsavedFormEdits: false,
    savedConfigSnapshot: null,
    config: null,
    pumpModels: { models: [], registers: {} },
    haInfo: {},
    telemetry: {},
    evaluation: {},
    stats24h: {},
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
    return res.json();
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
    return p.connection_type === "myuplink" ? "s_series" : "f_series";
  };

  NP.getRegisterHint = function getRegisterHint(key, series, connType) {
    const regs = (NP.state.pumpModels && NP.state.pumpModels.registers) || {};
    let eff = series;
    if (eff !== "f_series" && eff !== "s_series") {
      eff = connType === "myuplink" ? "s_series" : "f_series";
    }
    const primary = (regs[eff] && regs[eff][key]) || "";
    if (primary) return primary;
    if (eff === "s_series") {
      return (regs.s_series && regs.s_series[key]) || "";
    }
    return (regs.f_series && regs.f_series[key]) || "";
  };

  NP.nibeSupplyAtOutdoor = function nibeSupplyAtOutdoor(outdoorC, slope, offset, minSup, maxSup) {
    const raw = 20.0 + (20.0 - outdoorC) * (slope * 0.115) + offset * (slope / 10.0 + 1.0);
    return Math.max(minSup, Math.min(maxSup, raw));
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
