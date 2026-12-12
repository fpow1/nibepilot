/* NibePilot Main UI Controller – Clean Overview, Dedicated Feature Tabs & Unified 7-Day VV-AI View */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  function updateThemeButton() {
    const { state, t } = NP;
    const btn = document.getElementById("btnThemeToggle");
    if (!btn) return;
    const pref = state.themePreference || "auto";
    if (pref === "light") {
      btn.textContent = t("theme_light");
      btn.title = t("theme_title_light");
    } else if (pref === "dark") {
      btn.textContent = t("theme_dark");
      btn.title = t("theme_title_dark");
    } else {
      btn.textContent = t("theme_auto");
      btn.title = t("theme_title_auto");
    }
  }

  function applyTheme(redraw = true) {
    const { state } = NP;
    const resolved = NP.resolveTheme(state.themePreference);
    state.theme = resolved;
    document.documentElement.setAttribute("data-theme", resolved);
    const meta = document.getElementById("metaThemeColor");
    if (meta) {
      meta.setAttribute("content", resolved === "light" ? "#f5f5f7" : "#090b10");
    }
    updateThemeButton();
    if (redraw) {
      redrawVisibleCharts();
    }
  }

  function bindSystemThemeListener() {
    const { state } = NP;
    const onSystemChange = () => {
      if (state.themePreference !== "auto") return;
      const next = NP.resolveTheme("auto");
      if (next !== state.theme) {
        applyTheme(true);
      }
    };
    try {
      if (window.matchMedia) {
        const mq = window.matchMedia("(prefers-color-scheme: dark)");
        if (mq.addEventListener) {
          mq.addEventListener("change", onSystemChange);
        } else if (mq.addListener) {
          mq.addListener(onSystemChange);
        }
      }
    } catch (_e) {}
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) onSystemChange();
    });
  }

  async function init() {
    const { state, api, deepClone } = NP;
    applyTheme(false);
    bindSystemThemeListener();
    bindStaticEvents();
    if (NP.initEntityPicker) NP.initEntityPicker();

    const boot = await api("bootstrap");
    applyBootstrapData(boot);
    state.savedConfigSnapshot = deepClone(state.config);

    const [entResp, histResp, dailyResp] = await Promise.all([
      api("entities"),
      api(`history?hours=${state.historyHours}`),
      api(`history/daily?days=${state.dailyHistoryDays}`),
    ]);
    state.entitiesCatalog = entResp.entities || [];
    state.history = histResp.history || [];
    state.dailyHistory = dailyResp || { days: [], summary: {} };
    populateEntitiesDatalist();

    NP.renderFormsFromConfig();
    NP.renderAll();

    if (!state.config.wizard_completed) {
      openWizard();
    } else {
      maybeShowBetaNotice();
    }

    setInterval(pollLiveSnapshot, 25000);
    window.addEventListener("resize", redrawVisibleCharts);
  }

  // Balance tile strips so rows are even (6 tiles -> 3+3, not 4+2 with
  // empty cells). Columns = fewest rows that fit, spread evenly.
  const STRIP_MIN_TILE = 145;
  const STRIP_GAP = 10;
  function balanceStrip(el) {
    const n = el.children.length;
    const w = el.clientWidth;
    if (!n || !w) return;
    const maxCols = Math.max(1, Math.floor((w + STRIP_GAP) / (STRIP_MIN_TILE + STRIP_GAP)));
    const rows = Math.ceil(n / maxCols);
    const cols = Math.ceil(n / rows);
    el.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
  }
  const stripObserver = typeof ResizeObserver !== "undefined"
    ? new ResizeObserver((entries) => entries.forEach((e) => balanceStrip(e.target)))
    : null;
  let stripBalanceQueued = false;
  NP.queueStripBalance = () => {
    if (stripBalanceQueued) return;
    stripBalanceQueued = true;
    requestAnimationFrame(() => {
      stripBalanceQueued = false;
      document.querySelectorAll(".live-mini-strip").forEach((el) => {
        if (stripObserver && !el.dataset.balanced) {
          el.dataset.balanced = "1";
          stripObserver.observe(el);
        }
        balanceStrip(el);
      });
    });
  };

  function redrawVisibleCharts() {
    NP.drawCurvePreviewChart();
    NP.drawScheduleChart();
    NP.drawVvAiChart();
    NP.drawHistoryChart();
    if (NP.drawIndoorChart) NP.drawIndoorChart();
    if (NP.drawWeatherChart) NP.drawWeatherChart();
    if (NP.drawDailyHistoryChart) NP.drawDailyHistoryChart();
  }

  function closeMobileSidebar() {
    const sb = document.getElementById("appSidebar");
    const bd = document.getElementById("sidebarBackdrop");
    if (sb) sb.classList.remove("open");
    if (bd) bd.classList.remove("open");
  }

  function activateTab(tabName) {
    const { state, t } = NP;
    if (NP.closeEntityPicker) NP.closeEntityPicker();
    state.activeTab = tabName;
    document.querySelectorAll("#navTabs .nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-pane").forEach((p) => {
      p.classList.toggle("active", p.id === `pane-${tabName}`);
    });
    const titleEl = document.getElementById("activePageTitle");
    if (titleEl) {
      titleEl.textContent = t(`tab_${tabName}`);
    }
    const decBanner = document.getElementById("decisionBanner");
    if (decBanner) {
      decBanner.style.display = tabName === "overview" ? "" : "none";
    }
    closeMobileSidebar();
    NP.updateSaveBarVisibility();
    // v1.9.13: refresh the inactive-entities banner when the config
    // tab opens (fetched on demand only, never on the 25 s poll).
    if (tabName === "entities" && typeof NP.refreshInactiveEntitiesBanner === "function") {
      NP.refreshInactiveEntitiesBanner();
    }
    if (tabName === "diagnostics" && typeof NP.refreshWeeklyReport === "function") {
      NP.refreshWeeklyReport();
    }
    redrawVisibleCharts();
  }

  function applyBootstrapData(boot) {
    const { state } = NP;
    state.config = boot.config;
    if (boot.pump_models) state.pumpModels = boot.pump_models;
    if (boot.connection_profiles) state.connectionProfiles = boot.connection_profiles;
    if (boot.entity_specs) state.entitySpecs = boot.entity_specs;
    state.haInfo = boot.ha_info || {};
    state.telemetry = boot.telemetry || {};
    state.evaluation = boot.evaluation || {};
    state.advisor = boot.advisor || null;
    state.stats24h = boot.stats_24h || {};
    state.configWarnings = Array.isArray(boot.config_warnings) ? boot.config_warnings : [];
    state.writeSafety = boot.write_safety || null;
    state.mappingProfile = boot.mapping_profile || null;
    state.logs = boot.logs || [];

    const cfgLang = state.config.language || "auto";
    if (cfgLang === "sv" || cfgLang === "en") {
      state.lang = cfgLang;
    } else {
      state.lang = state.haInfo.language === "en" ? "en" : "sv";
    }
  }

  async function pollLiveSnapshot() {
    const { state, api, deepClone } = NP;
    try {
      const snap = await api(`state?hours=${state.historyHours}`, "GET");
      if (snap.config && snap.config.pump_settings && state.config) {
        state.config.pump_settings = snap.config.pump_settings;
        if (!state.hasUnsavedFormEdits) {
          state.config = snap.config;
          state.savedConfigSnapshot = deepClone(snap.config);
        }
      }
      state.telemetry = snap.telemetry || state.telemetry;
      state.evaluation = snap.evaluation || state.evaluation;
      if (snap.advisor) state.advisor = snap.advisor;
      state.stats24h = snap.stats_24h || state.stats24h;
      if (Array.isArray(snap.config_warnings)) state.configWarnings = snap.config_warnings;
      if (snap.write_safety) state.writeSafety = snap.write_safety;
      if (snap.mapping_profile) state.mappingProfile = snap.mapping_profile;
      state.logs = snap.logs || state.logs;
      state.history = snap.history || state.history;
      NP.renderLiveViews();
    } catch (e) {
      console.warn("Snapshot poll warning:", e);
    }
  }

  async function fetchDailyHistory(days) {
    const { state, api } = NP;
    try {
      const res = await api(`history/daily?days=${days}`);
      if (res && Array.isArray(res.days)) {
        state.dailyHistory = res;
        renderDailyHistorySection();
        if (NP.drawDailyHistoryChart) NP.drawDailyHistoryChart();
      }
    } catch (e) {
      console.warn("Daily history fetch warning:", e);
    }
  }

  // v1.9.13: inactive-entities banner for the config tab. Fetched on
  // demand only (it lists HA entities, like discovery) — never on the
  // 25 s poll. Silent on failure: no banner is better than an error.
  NP.refreshInactiveEntitiesBanner = async function refreshInactiveEntitiesBanner() {
    const { state, api } = NP;
    if (!state.config || typeof NP.renderInactiveEntitiesBanner !== "function") return;
    try {
      const data = await api("inactive-entities", "GET");
      state.inactiveEntities = data;
      NP.renderInactiveEntitiesBanner(data);
    } catch (e) {
      console.warn("Inactive entities fetch warning:", e);
    }
  };

  async function forceRefreshNow() {
    const { state, api, deepClone } = NP;
    try {
      const [res, entResp, hist, daily] = await Promise.all([
        api("evaluate", "POST"),
        api("entities"),
        api(`history?hours=${state.historyHours}`),
        api(`history/daily?days=${state.dailyHistoryDays}`),
      ]);
      if (res.config && state.config && !state.hasUnsavedFormEdits) {
        state.config = res.config;
        state.savedConfigSnapshot = deepClone(res.config);
      }
      state.entitiesCatalog = entResp.entities || state.entitiesCatalog;
      populateEntitiesDatalist();
      state.telemetry = res.telemetry || state.telemetry;
      state.evaluation = res.evaluation || state.evaluation;
      state.stats24h = res.stats_24h || state.stats24h;
      state.logs = res.logs || state.logs;
      state.history = hist.history || state.history;
      if (daily && Array.isArray(daily.days)) {
        state.dailyHistory = daily;
      }
      if (!state.hasUnsavedFormEdits) {
        NP.renderEntitiesListOnly();
      }
      NP.renderLiveViews();
    } catch (e) {
      console.warn("Manual refresh warning:", e);
    }
  }

  function populateEntitiesDatalist() {
    if (NP.refreshEntityPickerIfOpen) NP.refreshEntityPickerIfOpen();
  }

  const HOME_ENTITY_KEYS = new Set([
    "indoor_temp_s1",
    "indoor_temp_s2",
    "indoor_temp_s3",
    "indoor_temp_s4",
    "extra_room_1",
    "extra_room_2",
    "price_sensor",
    "house_power_sensor",
    "pump_power_sensor",
    "pump_power_sensor_2",
    "weather_entity",
    "co2_sensor",
    "humidity_sensor",
    "away_mode_entity",
  ]);

  // v1.9.22: zero-hit text; names the number of disabled Nibe entities
  // in HA when the backend can count them via the entity registry. Only
  // asked after a zero-hit search, so a normal search stays fast.
  async function discoverNoneText() {
    let n = 0;
    try {
      const r = await NP.api("disabled_pump_entities");
      const c = r && r.counts;
      n = c && Number.isFinite(Number(c.total)) ? Number(c.total) : 0;
    } catch (_) {
      n = 0;
    }
    return n > 0 ? NP.t("discover_none_pump_disabled").replace("{n}", String(n)) : NP.t("discover_none_pump");
  }

  function mergeDiscoveredEntities(matched, options = {}) {
    const { state } = NP;
    if (!state.config) return { totalMatched: 0, pumpMatched: 0 };
    state.config.entities = state.config.entities || {};
    const replacePump = Boolean(options.replacePumpEntities);
    const validIds = new Set((state.entitiesCatalog || []).map((e) => e.entity_id));
    let totalMatched = 0;
    let pumpMatched = 0;
    Object.entries(matched || {}).forEach(([k, v]) => {
      if (!v) return;
      totalMatched += 1;
      if (!HOME_ENTITY_KEYS.has(k)) {
        pumpMatched += 1;
      }
      const cur = state.config.entities[k];
      const canReplacePump = replacePump && !HOME_ENTITY_KEYS.has(k);
      if (!cur || canReplacePump || (validIds.size > 0 && !validIds.has(cur))) {
        state.config.entities[k] = v;
      }
    });
    return { totalMatched, pumpMatched };
  }

  async function triggerHotWaterBoostNow() {
    const { state, t, api, showToast } = NP;
    const res = await api("boost_hotwater", "POST");
    state.telemetry = res.telemetry || state.telemetry;
    state.evaluation = res.evaluation || state.evaluation;
    state.logs = res.logs || state.logs;
    NP.renderLiveViews();
    showToast(t("boost_hw_toast"));
  }

  function bindStaticEvents() {
    const { state, t, api, showToast, openFeatureHelp, guessCompressorType, deepClone, markDirty, setDeep } = NP;

    document.querySelectorAll("#navTabs .nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => activateTab(btn.dataset.tab));
    });

    const sbBtn = document.getElementById("btnSidebarToggle");
    const sbBackdrop = document.getElementById("sidebarBackdrop");
    if (sbBtn) {
      sbBtn.addEventListener("click", () => {
        const sb = document.getElementById("appSidebar");
        const isOpen = sb && sb.classList.toggle("open");
        if (sbBackdrop) sbBackdrop.classList.toggle("open", Boolean(isOpen));
      });
    }
    if (sbBackdrop) {
      sbBackdrop.addEventListener("click", closeMobileSidebar);
    }

    document.querySelectorAll("#historySeriesToggles [data-hseries]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.hseries;
        state.historySeries[key] = !state.historySeries[key];
        btn.classList.toggle("is-off", !state.historySeries[key]);
        NP.drawHistoryChart();
      });
    });

    document.querySelectorAll("#historyHoursSegmented .seg-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const hrs = Number(btn.dataset.hours || 24);
        state.historyHours = hrs;
        document.querySelectorAll("#historyHoursSegmented .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        try {
          const hist = await api(`history?hours=${hrs}`);
          state.history = hist.history || state.history;
          NP.drawHistoryChart();
          if (NP.drawIndoorChart) NP.drawIndoorChart();
        } catch (e) {
          console.warn("History fetch warning:", e);
        }
      });
    });

    document.querySelectorAll("#vvAiSeriesToggles [data-vvseries]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.vvseries;
        state.vvAiSeries[key] = !state.vvAiSeries[key];
        btn.classList.toggle("is-off", !state.vvAiSeries[key]);
        NP.drawVvAiChart();
      });
    });

    document.querySelectorAll("#logFilterSegmented .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.logFilter = btn.dataset.lfilter;
        document.querySelectorAll("#logFilterSegmented .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        renderDiagnostics();
      });
    });

    document.querySelectorAll("#dailyRangeSegmented .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const days = Number(btn.dataset.days || 90);
        state.dailyHistoryDays = days;
        document.querySelectorAll("#dailyRangeSegmented .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        fetchDailyHistory(days);
      });
    });

    const entitySearchEl = document.getElementById("entityFilterInput");
    if (entitySearchEl) {
      entitySearchEl.addEventListener("input", (ev) => {
        document.querySelectorAll('[data-cfg-str^="entities."]').forEach((inp) => {
          setDeep(state.config, inp.dataset.cfgStr, inp.value.trim());
        });
        state.entitySearchQuery = ev.target.value || "";
        NP.renderEntitiesListOnly();
      });
    }

    const btnBoostQuick = document.getElementById("btnBoostHwQuick");
    if (btnBoostQuick) btnBoostQuick.addEventListener("click", triggerHotWaterBoostNow);
    const btnBoostTab = document.getElementById("btnBoostHwTab");
    if (btnBoostTab) btnBoostTab.addEventListener("click", triggerHotWaterBoostNow);

    async function applyOperationMode(targetMode, clearLog) {
      const body = { operation_mode: targetMode };
      if (clearLog) body.clear_log = true;
      const res = await api("mode", "POST", body);
      state.config.operation_mode = res.config.operation_mode;
      if (res.config && res.config.pump_backup_snapshot) {
        state.config.pump_backup_snapshot = res.config.pump_backup_snapshot;
      }
      if (state.savedConfigSnapshot) {
        state.savedConfigSnapshot.operation_mode = res.config.operation_mode;
        if (res.config && res.config.pump_backup_snapshot) {
          state.savedConfigSnapshot.pump_backup_snapshot = deepClone(res.config.pump_backup_snapshot);
        }
      }
      state.evaluation = res.evaluation;
      state.logs = res.logs || state.logs;
      NP.renderLiveViews();
      renderDirectPumpControls(); // v1.9.18: pump tiles lock/unlock with the mode
      if (!state.muteAutoPopups) {
        openFeatureHelp(`mode.${targetMode}`, targetMode !== "paused", true);
      }
    }

    document.querySelectorAll("#modePills .mode-pill").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const targetMode = btn.dataset.mode;
        if (targetMode === "active" && state.config && state.config.operation_mode !== "active") {
          const modal = document.getElementById("confirmActiveModeModal");
          const clearBox = document.getElementById("chkClearLogOnActive");
          if (clearBox) clearBox.checked = false;
          if (modal) {
            modal.classList.add("open");
            return;
          }
        }
        await applyOperationMode(targetMode);
      });
    });

    const btnCancelAct = document.getElementById("btnCancelActiveMode");
    const btnConfirmAct = document.getElementById("btnConfirmActiveModeNow");
    const actModal = document.getElementById("confirmActiveModeModal");
    if (btnCancelAct && actModal) {
      btnCancelAct.addEventListener("click", () => actModal.classList.remove("open"));
    }
    if (actModal) {
      actModal.addEventListener("click", (ev) => {
        if (ev.target.id === "confirmActiveModeModal") actModal.classList.remove("open");
      });
    }
    if (btnConfirmAct && actModal) {
      btnConfirmAct.addEventListener("click", async () => {
        actModal.classList.remove("open");
        const clearBox = document.getElementById("chkClearLogOnActive");
        await applyOperationMode("active", Boolean(clearBox && clearBox.checked));
      });
    }

    const vvDet = document.getElementById("vvAiChartDetails");
    if (vvDet) {
      vvDet.addEventListener("toggle", () => {
        if (vvDet.open) requestAnimationFrame(() => NP.drawVvAiChart());
      });
    }

    document.getElementById("btnHelpPopupOk").addEventListener("click", () => {
      document.getElementById("helpPopupModal").classList.remove("open");
    });
    document.getElementById("helpPopupModal").addEventListener("click", (ev) => {
      if (ev.target.id === "helpPopupModal") {
        document.getElementById("helpPopupModal").classList.remove("open");
      }
    });
    document.getElementById("chkMuteAutoPopups").addEventListener("change", (ev) => {
      state.muteAutoPopups = ev.target.checked;
      localStorage.setItem("nibepilot_mute_popups", state.muteAutoPopups ? "1" : "0");
    });
    document.addEventListener("click", (ev) => {
      if (ev.target && ev.target.id === "btnClearAwayReturn") {
        if (state.config && state.config.quick_modes) {
          state.config.quick_modes.away_return_at = "";
          markDirty(true);
          NP.renderFormsFromConfig();
          renderQuickModesUI();
        }
        return;
      }
      const helpBtn = ev.target.closest("[data-help-key]");
      if (helpBtn) {
        ev.preventDefault();
        openFeatureHelp(helpBtn.dataset.helpKey, null, true);
      }
    });

    const MASTER_CASCADES = {
      "indoor.enabled": ["indoor.dm_brake_enabled", "indoor.dm_reset_enabled"],
      "weather.enabled": ["weather.wind_enabled", "weather.sun_enabled"],
      "price.enabled": ["price.include_vat", "price.min_indoor_guard_enabled", "price.fast_start_dm_enabled"],
      "hotwater.enabled": [
        "hotwater.vv_ai_learning_enabled",
        "hotwater.vv_ai_use_price",
        "hotwater.auto_luxury_enabled",
      ],
      "fan.enabled": ["fan.co2_enabled", "fan.humidity_enabled", "fan.low_cpr_enabled"],
      "rmu40.enabled": ["rmu40.s1_enabled", "rmu40.s2_enabled", "rmu40.s3_enabled", "rmu40.s4_enabled"],
    };

    document.addEventListener("input", (ev) => {
      const el = ev.target;
      if (!el || !el.dataset) return;
      if (el.dataset.cfgNum || el.dataset.cfgStr) {
        markDirty(true);
      }
      if (el.type === "range" && el.classList.contains("apple-range")) {
        const minV = Number(el.min);
        const maxV = Number(el.max);
        const val = Number(el.value);
        const pct = Math.max(0, Math.min(100, ((val - minV) / Math.max(1e-6, maxV - minV)) * 100));
        el.style.setProperty("--pct", `${pct.toFixed(1)}%`);
        const wrap = el.closest(".slider-field");
        const badge = wrap && wrap.querySelector(".slider-val-badge");
        if (badge) {
          const digits = Number(el.dataset.digits || 0);
          const sign = el.dataset.plus === "1" && val > 0 ? "+" : "";
          const unit = el.dataset.unit || "";
          badge.textContent = `${sign}${val.toFixed(digits)}${unit}`;
        }
      }
    });

    document.addEventListener("change", (ev) => {
      const el = ev.target;
      if (!el || !el.dataset) return;

      if (el.dataset.cfgBool) {
        const path = el.dataset.cfgBool;
        // v1.9.21: the myUplink control beta needs an explicit "I understand".
        if (path === "pump_profile.myuplink_control_beta" && el.checked && !el.dataset.muBetaOk) {
          el.checked = false;
          NP.confirmMyuplinkBeta().then((ok) => {
            if (!ok) return;
            el.dataset.muBetaOk = "1";
            el.checked = true;
            el.dispatchEvent(new Event("change", { bubbles: true }));
            delete el.dataset.muBetaOk;
          });
          return;
        }
        NP.syncDraftToStateConfig();
        if (!el.checked && MASTER_CASCADES[path]) {
          MASTER_CASCADES[path].forEach((childPath) => {
            setDeep(state.config, childPath, false);
          });
        }
        NP.renderFormsFromConfig();
        NP.renderAll();
        if (!state.muteAutoPopups) {
          openFeatureHelp(path, el.checked, false);
        }
      } else if (el.dataset.cfgStr) {
        if (el.dataset.cfgStr === "pump_profile.model_id") {
          NP.applyPumpModelPreset(el.value, state.config);
          markDirty(true);
          NP.renderFormsFromConfig();
          NP.renderAll();
        } else {
          NP.syncDraftToStateConfig();
          if (
            [
              "pump_profile.connection_type",
              "pump_profile.pump_series",
              "pump_profile.pump_type",
              "pump_profile.compressor_type",
              "pump_profile.emitter_type",
              "pump_profile.climate_systems",
              "pump_profile.boreholes",
              "hotwater.strategy",
              "price.source",
              "weather.source",
              "rmu40.mode",
            ].includes(el.dataset.cfgStr)
          ) {
            NP.renderFormsFromConfig();
            NP.renderAll();
          } else if (el.dataset.cfgStr.startsWith("entities.")) {
            NP.renderEntitiesListOnly();
          }
        }
      }
    });

    document.getElementById("btnLangToggle").addEventListener("click", async () => {
      state.lang = state.lang === "sv" ? "en" : "sv";
      if (state.config) {
        const res = await api("config", "POST", { language: state.lang });
        state.config.language = res.config.language;
        if (state.savedConfigSnapshot) {
          state.savedConfigSnapshot.language = res.config.language;
        }
      }
      NP.renderFormsFromConfig();
      NP.renderAll();
    });

    document.getElementById("btnThemeToggle").addEventListener("click", () => {
      const order = ["auto", "light", "dark"];
      const idx = order.indexOf(state.themePreference);
      state.themePreference = order[(idx + 1) % order.length];
      localStorage.setItem("nibepilot_theme", state.themePreference);
      applyTheme(true);
    });

    document.getElementById("btnRefresh").addEventListener("click", forceRefreshNow);

    document.getElementById("btnBetaNoticeOk")?.addEventListener("click", async () => {
      document.getElementById("betaNoticeModal").classList.remove("open");
      if (!state.config) return;
      try {
        const res = await api("config", "POST", { beta_notice_ack: BETA_NOTICE_ID });
        state.config.beta_notice_ack = res.config.beta_notice_ack;
        if (state.savedConfigSnapshot) state.savedConfigSnapshot.beta_notice_ack = res.config.beta_notice_ack;
      } catch (err) {
        console.error("Beta notice ack failed:", err);
      }
    });

    // v1.9.16: reset the energy/cost counters to start today, or show
    // all history again. Only a start date is stored; no data is deleted.
    document.getElementById("energyWindowsCard")?.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-energy-reset]");
      if (!btn || !state.config) return;
      const d = new Date();
      const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      const value = btn.dataset.energyReset === "today" ? today : "";
      btn.disabled = true;
      try {
        const res = await api("config", "POST", { energy_counter_since: value });
        state.config.energy_counter_since = res.config.energy_counter_since;
        if (state.savedConfigSnapshot) state.savedConfigSnapshot.energy_counter_since = res.config.energy_counter_since;
        await forceRefreshNow();
      } finally {
        btn.disabled = false;
      }
    });
    document.getElementById("btnSaveConfig").addEventListener("click", saveAllForms);
    document.getElementById("btnDiscardConfig").addEventListener("click", discardUnsavedChanges);

    document.getElementById("btnAutoDiscoverMain").addEventListener("click", async () => {
      NP.syncDraftToStateConfig();
      const prof = (state.config && state.config.pump_profile) || {};
      const connType = prof.connection_type || "auto";
      const modelId = prof.model_id || "";
      const effSeries = prof.model_id === "custom" ? (prof.pump_series || "auto") : NP.getEffectivePumpSeries(prof);
      const csCount = Math.max(1, Math.min(4, Number(prof.climate_systems || 1)));
      const [entResp, disc] = await Promise.all([
        api("entities"),
        api("discover", "POST", {
          connection_type: connType,
          model_id: modelId,
          pump_series: effSeries,
          climate_systems: csCount,
        }),
      ]);
      if (entResp && Array.isArray(entResp.entities)) {
        state.entitiesCatalog = entResp.entities;
        populateEntitiesDatalist();
      }
      const stats = mergeDiscoveredEntities(disc.matched_entities || {}, { replacePumpEntities: true });
      markDirty(true);
      NP.renderFormsFromConfig();
      NP.refreshInactiveEntitiesBanner();
      if (stats.pumpMatched === 0) {
        showToast(await discoverNoneText());
      } else {
        showToast(t("discover_done_count").replace("{n}", String(stats.totalMatched)));
      }
    });

    const btnBackupCapture = document.getElementById("btnBackupCapture");
    if (btnBackupCapture) {
      btnBackupCapture.addEventListener("click", async () => {
        const res = await api("backup/capture", "POST");
        if (res && res.config) {
          state.config = res.config;
          if (state.savedConfigSnapshot) state.savedConfigSnapshot.pump_backup_snapshot = deepClone(res.config.pump_backup_snapshot);
        }
        if (res && res.logs) state.logs = res.logs;
        NP.renderLiveViews();
        showToast(t("backup_saved_toast"));
      });
    }

    const btnBackupRestore = document.getElementById("btnBackupRestore");
    if (btnBackupRestore) {
      btnBackupRestore.addEventListener("click", async () => {
        try {
          const res = await api("backup/restore", "POST");
          if (res && res.config) {
            state.config = res.config;
            state.savedConfigSnapshot = deepClone(res.config);
            markDirty(false);
          }
          if (res && res.evaluation) state.evaluation = res.evaluation;
          if (res && res.logs) state.logs = res.logs;
          NP.renderFormsFromConfig();
          NP.renderAll();
          if (res && res.ok === false) {
            const missed = (res.failed || []).map((item) => item.target).filter(Boolean).join(", ");
            showToast(t("backup_restore_incomplete") + (missed ? " " + missed : ""));
          } else {
            showToast(t("backup_restored_toast"));
          }
        } catch (err) {
          showToast(err && err.message ? err.message : String(err));
        }
      });
    }

    const btnAckAlarm = document.getElementById("btnAckAlarm");
    if (btnAckAlarm) {
      btnAckAlarm.addEventListener("click", async () => {
        const tel = state.telemetry || {};
        const codeStr = String(
          tel.alarm_code !== null && tel.alarm_code !== undefined && tel.alarm_code !== 0
            ? tel.alarm_code
            : tel.alarm_text || ""
        ).trim();
        if (!codeStr) return;
        const msg = t("confirm_ack_alarm").replace("{code}", codeStr);
        if (!window.confirm(msg)) return;
        const res = await api("alarm/acknowledge", "POST", { code: codeStr });
        if (res && res.config) {
          state.config = res.config;
          state.savedConfigSnapshot = deepClone(res.config);
        }
        if (res && res.telemetry) state.telemetry = res.telemetry;
        if (res && res.evaluation) state.evaluation = res.evaluation;
        if (res && res.logs) state.logs = res.logs;
        NP.renderLiveViews();
        showToast(t("alarm_acked_toast"));
      });
    }

    const alertsListEl = document.getElementById("diagAlertsList");
    if (alertsListEl) {
      alertsListEl.addEventListener("click", async (ev) => {
        if (!ev.target || ev.target.id !== "btnClearAckAlarm") return;
        const res = await api("alarm/clear_ack", "POST", {});
        if (res && res.config) {
          state.config = res.config;
          state.savedConfigSnapshot = deepClone(res.config);
        }
        if (res && res.telemetry) state.telemetry = res.telemetry;
        if (res && res.evaluation) state.evaluation = res.evaluation;
        if (res && res.logs) state.logs = res.logs;
        NP.renderLiveViews();
        showToast(t("alarm_ack_cleared_toast"));
      });
    }

    // Safe 2-step Factory Reset confirmation modal
    document.getElementById("btnFactoryReset").addEventListener("click", () => {
      document.getElementById("confirmResetModal").classList.add("open");
    });
    document.getElementById("btnCancelReset").addEventListener("click", () => {
      document.getElementById("confirmResetModal").classList.remove("open");
    });
    document.getElementById("confirmResetModal").addEventListener("click", (ev) => {
      if (ev.target.id === "confirmResetModal") {
        document.getElementById("confirmResetModal").classList.remove("open");
      }
    });
    document.getElementById("btnConfirmResetNow").addEventListener("click", async () => {
      document.getElementById("confirmResetModal").classList.remove("open");
      const res = await api("config/reset", "POST");
      state.config = res.config;
      state.savedConfigSnapshot = deepClone(res.config);
      markDirty(false);
      state.telemetry = res.telemetry;
      state.evaluation = res.evaluation;
      state.stats24h = res.stats_24h || state.stats24h;
      state.logs = res.logs || state.logs;
      NP.renderFormsFromConfig();
      NP.renderAll();
      showToast(t("reset_done_toast"));
    });

    // Wizard events
    function syncWizardUiForPumpType(pt) {
      document.querySelectorAll("#wizPumpChoices .pump-choice").forEach((c) => c.classList.toggle("selected", c.dataset.ptype === pt));
      document.getElementById("wizFlmRow").style.display = pt === "ground" ? "flex" : "none";
      const boreRow = document.getElementById("wizBoreholeRow");
      if (boreRow) boreRow.style.display = pt === "ground" ? "block" : "none";
    }

    function applyWizardModelSelection(modelId) {
      const spec = NP.getPumpModelSpec(modelId);
      const customRow = document.getElementById("wizCustomModelRow");
      const nameInp = document.getElementById("wizModelName");
      const isCustom = !spec || spec.id === "custom";
      if (customRow) customRow.style.display = isCustom ? "flex" : "none";
      if (!isCustom) {
        if (nameInp) nameInp.value = spec.name;
        syncWizardUiForPumpType(spec.pump_type || "ground");
        document.getElementById("wizCompressorType").value = spec.compressor_type || "inverter";
        const wizConnSelEl = document.getElementById("wizConnectionType");
        if (wizConnSelEl && wizConnSelEl.value !== "myuplink" && wizConnSelEl.value !== "auto") {
          wizConnSelEl.value = spec.series === "s_series" ? "modbus_tcp" : "nibegw";
        }
      }
      if (NP.syncWizardControlChoice) NP.syncWizardControlChoice();
      NP.renderWizardQuickEntities();
    }

    document.getElementById("btnWizard").addEventListener("click", openWizard);
    document.getElementById("btnWizardClose").addEventListener("click", () => {
      document.getElementById("wizardModal").classList.remove("open");
    });

    const wizModelEl = document.getElementById("wizModelId");
    if (wizModelEl) {
      wizModelEl.addEventListener("change", (ev) => {
        applyWizardModelSelection(ev.target.value);
      });
    }

    const wizConnSel = document.getElementById("wizConnectionType");
    // v1.9.17: "who controls the pump?" cards mirror the connection select.
    function syncWizardControlChoice() {
      const v = wizConnSel ? wizConnSel.value : "";
      document.querySelectorAll("#wizControlChoices .pump-choice").forEach((c) => c.classList.toggle("selected", c.dataset.conn === v));
    }
    NP.syncWizardControlChoice = syncWizardControlChoice;
    if (wizConnSel) {
      wizConnSel.addEventListener("change", () => {
        syncWizardControlChoice();
        NP.renderWizardQuickEntities();
      });
    }
    document.querySelectorAll("#wizControlChoices .pump-choice").forEach((card) => {
      card.addEventListener("click", () => {
        if (!wizConnSel) return;
        wizConnSel.value = card.dataset.conn;
        wizConnSel.dispatchEvent(new Event("change"));
      });
    });

    const wizCsSel = document.getElementById("wizClimateSystems");
    if (wizCsSel) {
      wizCsSel.addEventListener("change", () => {
        NP.renderWizardQuickEntities();
      });
    }

    document.getElementById("wizModelName").addEventListener("input", (ev) => {
      const guessed = guessCompressorType(ev.target.value);
      if (guessed) {
        document.getElementById("wizCompressorType").value = guessed;
      }
      NP.renderWizardQuickEntities();
    });

    document.querySelectorAll("#wizPumpChoices .pump-choice").forEach((card) => {
      card.addEventListener("click", () => {
        const pt = card.dataset.ptype;
        syncWizardUiForPumpType(pt);
        const curModelId = wizModelEl ? wizModelEl.value : "";
        const curSpec = NP.getPumpModelSpec(curModelId);
        if (wizModelEl && (!curSpec || (curSpec.id !== "custom" && curSpec.pump_type !== pt))) {
          const fallbackModel = pt === "exhaust" ? "f750" : pt === "air_water" ? "f2120_vvm" : "f1245";
          wizModelEl.value = fallbackModel;
          applyWizardModelSelection(fallbackModel);
        }
      });
    });

    document.getElementById("btnWizardDiscover").addEventListener("click", async () => {
      const connEl = document.getElementById("wizConnectionType");
      const connType = connEl ? connEl.value : "auto";
      const modelId = wizModelEl ? wizModelEl.value : "";
      const spec = NP.getPumpModelSpec(modelId);
      const effSeries = spec && spec.id !== "custom" ? spec.series : "auto";
      const wizCsEl = document.getElementById("wizClimateSystems");
      const csCount = Math.max(1, Math.min(4, Number((wizCsEl && wizCsEl.value) || 1)));
      const [entResp, disc] = await Promise.all([
        api("entities"),
        api("discover", "POST", {
          connection_type: connType,
          model_id: modelId,
          pump_series: effSeries,
          climate_systems: csCount,
        }),
      ]);
      if (entResp && Array.isArray(entResp.entities)) {
        state.entitiesCatalog = entResp.entities;
        populateEntitiesDatalist();
      }
      const stats = mergeDiscoveredEntities(disc.matched_entities || {}, { replacePumpEntities: true });
      NP.renderWizardQuickEntities();
      document.getElementById("wizDiscoverStatus").textContent =
        stats.pumpMatched === 0
          ? await discoverNoneText()
          : t("discover_done_count").replace("{n}", String(stats.totalMatched));
    });

    document.getElementById("btnWizardFinish").addEventListener("click", async () => {
      const selectedCard = document.querySelector("#wizPumpChoices .pump-choice.selected");
      const ptype = selectedCard ? selectedCard.dataset.ptype : "ground";
      const emitter = document.getElementById("wizEmitterType").value;
      const connEl = document.getElementById("wizConnectionType");
      const modelId = wizModelEl ? wizModelEl.value : "custom";
      const spec = NP.getPumpModelSpec(modelId);
      const customName = document.getElementById("wizModelName").value.trim() || "Nibe";
      const modelName = spec && spec.id !== "custom" ? spec.name : customName;
      const pumpSeries = spec && spec.id !== "custom" ? spec.series : ((state.config && state.config.pump_profile && state.config.pump_profile.pump_series) || "auto");
      const quickEnts = {};
      document.querySelectorAll("[data-wiz-ent]").forEach((inp) => {
        quickEnts[inp.dataset.wizEnt] = inp.value.trim();
      });
      const suggestedLookahead = emitter === "radiators" ? 4 : 6;
      const patch = {
        wizard_completed: true,
        pump_profile: {
          model_id: modelId,
          pump_series: pumpSeries,
          connection_type: connEl ? connEl.value : "nibegw",
          pump_type: ptype,
          model_name: modelName,
          compressor_type: document.getElementById("wizCompressorType").value,
          emitter_type: emitter,
          climate_systems: Number(document.getElementById("wizClimateSystems").value),
          boreholes: ptype === "ground" ? Number(document.getElementById("wizBoreholes").value) : 1,
          has_flm: ptype === "ground" ? document.getElementById("wizHasFlm").checked : false,
        },
        weather: { lookahead_hours: suggestedLookahead },
        location: { price_area: document.getElementById("wizPriceArea").value },
        entities: quickEnts,
      };
      if (spec && spec.id !== "custom" && spec.typical_compressor_kw) {
        patch.house_profile = { compressor_kw: spec.typical_compressor_kw };
      }
      if (spec && !spec.supports_rmu40) {
        patch.rmu40 = { enabled: false };
      }
      // P2-2 (review): same save-time picker validation as the main
      // Save — the wizard's quick entities are free-text inputs too.
      // The wizard profile (not the saved one) classifies them.
      if (
        !validateEntitySelectionsForSave(
          quickEnts,
          NP.getActiveConnectionProfile ? NP.getActiveConnectionProfile(patch.pump_profile) : undefined
        )
      ) {
        return;
      }
      const wizFinishBtn = document.getElementById("btnWizardFinish");
      if (wizFinishBtn) wizFinishBtn.disabled = true;
      try {
        const res = await api("config", "POST", patch);
        state.config = res.config;
        state.savedConfigSnapshot = deepClone(res.config);
        markDirty(false);
        state.telemetry = res.telemetry;
        state.evaluation = res.evaluation;
        state.logs = res.logs || state.logs;
        document.getElementById("wizardModal").classList.remove("open");
        NP.renderFormsFromConfig();
        NP.renderAll();
        showToast(t("saved_toast"));
        maybeShowBetaNotice();
      } catch (err) {
        console.error("Wizard save failed:", err);
        const msg = state.lang === "en"
          ? `Save failed (${err && err.message ? err.message : "error"})`
          : `Sparning misslyckades (${err && err.message ? err.message : "fel"})`;
        showToast(msg);
      } finally {
        if (wizFinishBtn) wizFinishBtn.disabled = false;
      }
    });
  }

  function discardUnsavedChanges() {
    const { state, t, deepClone, markDirty, showToast } = NP;
    if (!state.savedConfigSnapshot) return;
    state.config = deepClone(state.savedConfigSnapshot);
    markDirty(false);
    NP.renderFormsFromConfig();
    NP.renderAll();
    showToast(t("discarded_toast"));
  }

  // P2-2 (review, v1.9.13): the picker blocks warned entities in
  // selectEntityId, but entity fields are free-text inputs and
  // auto-discovery merges past the picker — so validate again at Save
  // with the picker's own classification (NP.entityWarnClass).
  // Blocked selections ("Inkompatibel skrivdomän" / "Overifierat
  // skrivmål") stop the save; merely unverified ones ask once.
  // Entities missing from the catalog cannot be classified here (the
  // backend still blocks their writes fail-closed).
  function validateEntitySelectionsForSave(entitiesObj, profOverride) {
    const { state, t, showToast } = NP;
    if (typeof NP.entityWarnClass !== "function") return true;
    const catalog = state.entitiesCatalog || [];
    const blocked = [];
    let unverified = 0;
    Object.entries(entitiesObj || {}).forEach(([key, eid]) => {
      const id = String(eid || "").trim();
      if (!id) return;
      const ent = catalog.find((x) => x.entity_id === id);
      const warn = NP.entityWarnClass(key, ent, profOverride);
      if (warn === "blocked") blocked.push(key);
      else if (warn === "unverified") unverified += 1;
    });
    if (blocked.length > 0) {
      showToast(t("save_blocked_entities"));
      return false;
    }
    if (unverified > 0 && typeof window !== "undefined" && typeof window.confirm === "function") {
      if (!window.confirm(t("picker_confirm_unverified"))) return false;
    }
    return true;
  }

  async function saveAllForms() {
    const { state, t, api, showToast, deepClone, markDirty } = NP;
    const saveBtn = document.getElementById("btnSaveConfig");
    if (saveBtn) saveBtn.disabled = true;
    try {
      NP.syncDraftToStateConfig();
      if (!validateEntitySelectionsForSave(state.config.entities)) return;
      const res = await api("config", "POST", state.config);
      state.config = res.config;
      state.savedConfigSnapshot = deepClone(res.config);
      markDirty(false);
      state.telemetry = res.telemetry;
      state.evaluation = res.evaluation;
      if (res.advisor) state.advisor = res.advisor;
      state.stats24h = res.stats_24h || state.stats24h;
      state.logs = res.logs || state.logs;
      NP.renderFormsFromConfig();
      NP.renderAll();
      NP.refreshInactiveEntitiesBanner();
      showToast(t("saved_toast"));
    } catch (err) {
      console.error("Save failed:", err);
      markDirty(true);
      const msg = state.lang === "en"
        ? `Save failed (${err && err.message ? err.message : "error"})`
        : `Sparning misslyckades (${err && err.message ? err.message : "fel"})`;
      showToast(msg);
    } finally {
      if (saveBtn) saveBtn.disabled = false;
    }
  }

  // v1.9.17: one clear line on who controls the pump. The server says
  // whether this connection can write at all; the operation mode comes
  // from the config so the badge follows a mode switch at once.
  function renderControlBadge(curMode) {
    const { state, t } = NP;
    const el = document.getElementById("controlBadge");
    if (!el) return;
    const cm = (state.writeSafety && state.writeSafety.control_mode) || null;
    if (!cm) {
      el.classList.add("hidden");
      return;
    }
    let mode = cm.mode;
    if (curMode === "simulation") {
      mode = "simulation"; // v1.9.22: simulation works everywhere, no beta needed
    } else if (mode !== "monitor") {
      mode = curMode === "active" ? "controls" : "paused";
    }
    const labelKey =
      mode === "controls" && cm.beta === "myuplink"
        ? "control_badge_controls_mu_beta"
        : mode === "controls" && cm.s_beta
          ? "control_badge_controls_beta"
          : `control_badge_${mode}`;
    el.textContent = t(labelKey);
    el.title = t(`control_badge_title_${mode}`);
    el.className = `control-badge control-badge-${mode}`;
  }

  // v1.9.17: beta notice. Bump BETA_NOTICE_ID to show it again after a
  // release that users must know about.
  const BETA_NOTICE_ID = "1.9.17";
  function maybeShowBetaNotice() {
    const { state, t } = NP;
    const c = state.config;
    if (!c || c.beta_notice_ack === BETA_NOTICE_ID) return;
    const modal = document.getElementById("betaNoticeModal");
    if (!modal) return;
    const prof = c.pump_profile || {};
    const conn = String(prof.connection_type || "");
    const sOrCloud = prof.pump_series === "s_series" || conn === "modbus_tcp" || conn === "myuplink";
    document.getElementById("betaNoticeTitle").textContent = t("beta_title");
    const body = document.getElementById("betaNoticeBody");
    body.textContent = "";
    const parts = [t("beta_p1"), t("beta_p2")];
    if (sOrCloud) parts.push(t("beta_p_s_series"));
    parts.forEach((txt, idx) => {
      const p = document.createElement("p");
      p.textContent = txt;
      if (idx === 2) p.className = "beta-notice-warn";
      body.appendChild(p);
    });
    document.getElementById("betaNoticeReport").textContent = t("beta_report_btn");
    document.getElementById("btnBetaNoticeOk").textContent = t("btn_got_it");
    modal.classList.add("open");
  }
  NP.maybeShowBetaNotice = maybeShowBetaNotice;

  function openWizard() {
    const { state } = NP;
    const c = state.config;
    if (!c) return;
    const prof = c.pump_profile || {};
    const wizConnEl = document.getElementById("wizConnectionType");
    if (wizConnEl) wizConnEl.value = prof.connection_type || "nibegw";
    const wizModelEl = document.getElementById("wizModelId");
    const modelId = prof.model_id || "f1245";
    if (wizModelEl) {
      wizModelEl.innerHTML = NP.buildModelSelectOptionsHtml(modelId);
      wizModelEl.value = modelId;
    }
    const customRow = document.getElementById("wizCustomModelRow");
    if (customRow) customRow.style.display = modelId === "custom" ? "flex" : "none";
    document.getElementById("wizModelName").value = prof.model_name || "Nibe F1245";
    document.getElementById("wizCompressorType").value = prof.compressor_type || "on_off";
    document.getElementById("wizEmitterType").value = prof.emitter_type || "radiators";
    document.getElementById("wizClimateSystems").value = String(prof.climate_systems || 1);
    document.getElementById("wizPriceArea").value = c.location.price_area || "SE3";
    document.getElementById("wizHasFlm").checked = Boolean(prof.has_flm);
    const boreEl = document.getElementById("wizBoreholes");
    if (boreEl) boreEl.value = String(Math.max(1, Math.min(2, Number(prof.boreholes || 1))));
    const ground = (prof.pump_type || "ground") === "ground";
    document.getElementById("wizFlmRow").style.display = ground ? "flex" : "none";
    const boreRow = document.getElementById("wizBoreholeRow");
    if (boreRow) boreRow.style.display = ground ? "block" : "none";
    document.querySelectorAll("#wizPumpChoices .pump-choice").forEach((card) => {
      card.classList.toggle("selected", card.dataset.ptype === prof.pump_type);
    });
    if (NP.syncWizardControlChoice) NP.syncWizardControlChoice();
    NP.renderWizardQuickEntities();
    document.getElementById("wizardModal").classList.add("open");
  }

  // ------------------------------------------------------------------
  // Overview Clickable Module Summary Cards, Quick Modes & Nav Active Dots
  // ------------------------------------------------------------------
  async function toggleQuickMode(key, nextVal) {
    const { state, api, showToast, openFeatureHelp } = NP;
    try {
      const res = await api("quick_modes", "POST", { [key]: nextVal });
      if (res.config && state.config) {
        state.config.quick_modes = res.config.quick_modes;
        if (state.savedConfigSnapshot) {
          state.savedConfigSnapshot.quick_modes = NP.deepClone(res.config.quick_modes);
        }
      }
      state.telemetry = res.telemetry || state.telemetry;
      state.evaluation = res.evaluation || state.evaluation;
      state.stats24h = res.stats_24h || state.stats24h;
      state.logs = res.logs || state.logs;
      NP.renderLiveViews();
      if (!state.muteAutoPopups) {
        openFeatureHelp(`quick_modes.${key}`, nextVal, false);
      } else {
        showToast(NP.t("saved_toast"));
      }
    } catch (e) {
      console.warn("Quick mode toggle failed:", e);
    }
  }

  function renderQuickModesUI() {
    const { state, t, fmt, escapeHtml } = NP;
    const qm = (state.config && state.config.quick_modes) || {};
    const awayEval = (state.evaluation && state.evaluation.away) || {};
    // v1.9.22: summer mode is gone. This tile shows the pump's own
    // operating mode (47137, read only) and recommends Auto.
    const pumpOpMode = state.telemetry ? state.telemetry.pump_operating_mode : null;
    const opIsAuto = pumpOpMode === "auto";
    const opIsManual = pumpOpMode === "manual" || pumpOpMode === "add_heat_only";
    const opTitle = opIsAuto
      ? t("op_mode_title_auto")
      : opIsManual
        ? t(pumpOpMode === "manual" ? "op_mode_title_manual" : "op_mode_title_addheat")
        : t("op_mode_title");
    const opSub = opIsAuto ? t("op_mode_sub_auto") : opIsManual ? t("op_mode_sub_manual") : t("op_mode_sub_unknown");
    const opPill = opIsAuto ? "✓" : opIsManual ? "!" : "?";
    const opCls = opIsAuto ? "is-op-auto" : opIsManual ? "is-op-manual" : "";
    const awayOn = awayEval.phase
      ? Boolean(awayEval.active)
      : (Boolean(qm.away_mode_enabled) || Boolean(state.telemetry && state.telemetry.away_mode));

    let awaySubText = awayOn ? t("qm_away_sub_on") : t("qm_away_sub_off");
    if (awayOn && qm.away_return_at) {
      const dt = new Date(qm.away_return_at);
      const retStr = !Number.isNaN(dt.getTime())
        ? dt.toLocaleString(state.lang === "en" ? "en-GB" : "sv-SE", {
            day: "numeric",
            month: "short",
            hour: "2-digit",
            minute: "2-digit",
          })
        : String(qm.away_return_at).replace("T", " ");
      if (awayEval.preheat_active) {
        awaySubText = `🔥 ${t("qm_away_preheat_sub")} (${retStr})`;
      } else {
        const leadTxt = awayEval.required_preheat_hours ? ` · ~${fmt(awayEval.required_preheat_hours, 0)}h` : "";
        awaySubText = `${retStr}${leadTxt}`;
      }
    }

    const buildCardHtml = (includeHwBoost) => `
      <div class="quick-mode-btn quick-mode-info ${opCls}" role="status">
        <div>
          <div class="quick-mode-title">⚙️ ${escapeHtml(opTitle)}</div>
          <div class="quick-mode-sub">${escapeHtml(opSub)}</div>
        </div>
        <span class="quick-mode-pill">${escapeHtml(opPill)}</span>
      </div>
      <button type="button" class="quick-mode-btn ${awayOn ? "is-away-on" : ""}" data-qm-toggle="away_mode_enabled">
        <div>
          <div class="quick-mode-title">🧳 ${escapeHtml(t("qm_away_title"))}</div>
          <div class="quick-mode-sub">${escapeHtml(awaySubText)}</div>
        </div>
        <span class="quick-mode-pill">${escapeHtml(awayOn ? t("lbl_on_short") : t("lbl_off_short"))}</span>
      </button>
      ${
        includeHwBoost
          ? `<button type="button" class="quick-mode-btn is-hw-action" data-qm-boost-hw="1">
               <div>
                 <div class="quick-mode-title">🚿 ${escapeHtml(t("qm_hw_boost_title"))}</div>
                 <div class="quick-mode-sub">${escapeHtml(t("qm_hw_boost_sub"))}</div>
               </div>
               <span class="quick-mode-pill quick-mode-pill-action">${escapeHtml(t("qm_hw_boost_action"))}</span>
             </button>`
          : ""
      }`;

    const ovBar = document.getElementById("quickModesBarOverview");
    if (ovBar) {
      ovBar.innerHTML = buildCardHtml(true);
    }
    const panel = document.getElementById("quickModesPanel");
    if (panel) {
      panel.innerHTML = `<div class="quick-modes-grid">${buildCardHtml(false)}</div>`;
    }

    document.querySelectorAll("[data-qm-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.qmToggle;
        const cur = Boolean(state.config && state.config.quick_modes && state.config.quick_modes[key]);
        toggleQuickMode(key, !cur);
      });
    });
    document.querySelectorAll("[data-qm-boost-hw]").forEach((btn) => {
      btn.addEventListener("click", triggerHotWaterBoostNow);
    });
  }

  function renderOverviewModuleStripAndDots() {
    const { state } = NP;
    const c = state.config || {};
    const qm = c.quick_modes || {};

    const indoorOn = Boolean(c.indoor && c.indoor.enabled);
    const guardOn = Boolean(c.safety && c.safety.heater_guard_enabled);
    const weatherOn = Boolean(c.weather && c.weather.enabled);
    const priceOn = Boolean(c.price && c.price.enabled);
    const hwOn = Boolean(c.hotwater && c.hotwater.enabled);
    const fanOn = Boolean(c.fan && c.fan.enabled);
    const qmOn = Boolean(qm.away_mode_enabled);

    // v1.9.13 (P3-20): the #overviewModuleCards strip no longer exists in
    // index.html — only the nav-tab dots below are live. The dead pill
    // rendering was removed; do not re-add it without restoring the element.
    // v1.9.19: the curve tab is green whenever NibePilot actually writes the
    // curve offset (active mode on a writing connection), not only when the
    // heater guard or a quick mode is on. Everything NibePilot does to the
    // heating goes through the curve offset, so a grey dot there read as
    // "the curve is not controlled" while it was.
    const cm = (state.writeSafety && state.writeSafety.control_mode) || {};
    const curveControlled = cm.mode !== undefined && cm.mode !== "monitor" && c.operation_mode === "active";
    document.getElementById("tabDotCurve").classList.toggle("on", curveControlled || guardOn || qmOn);
    document.getElementById("tabDotIndoor").classList.toggle("on", indoorOn);
    document.getElementById("tabDotWeather").classList.toggle("on", weatherOn);
    document.getElementById("tabDotPrice").classList.toggle("on", priceOn);
    document.getElementById("tabDotHotwater").classList.toggle("on", hwOn);
    document.getElementById("tabDotFan").classList.toggle("on", fanOn);
  }

  // ------------------------------------------------------------------
  // Direct Curve & Stop Controls (Tab 2: Värmekurva & Inne)
  // ------------------------------------------------------------------
  const MANUAL_ENTITY_FOR_PS = {
    heat_curve_s1: "heat_curve_write_s1",
    heat_curve_s2: "heat_curve_write_s2",
    heat_curve_s3: "heat_curve_write_s3",
    heat_curve_s4: "heat_curve_write_s4",
    stop_heating_outdoor_c: "stop_heating_write",
    stop_additive_outdoor_c: "stop_additive_write",
    min_supply_s1_c: "min_supply_s1_write",
    max_supply_s1_c: "max_supply_s1_write",
  };

  // v1.9.18: in-app confirmation for a change written to the pump.
  NP.confirmPumpChange = function (title, fromTxt, toTxt) {
    const { t } = NP;
    return new Promise((resolve) => {
      const modal = document.getElementById("confirmPumpChangeModal");
      if (!modal) return resolve(false);
      document.getElementById("confirmPumpChangeText").textContent = t("pump_change_q")
        .replace("{name}", title)
        .replace("{from}", fromTxt)
        .replace("{to}", toTxt);
      const yes = document.getElementById("btnPumpChangeYes");
      const no = document.getElementById("btnPumpChangeNo");
      const done = (val) => {
        modal.classList.remove("open");
        yes.onclick = null;
        no.onclick = null;
        resolve(val);
      };
      yes.onclick = () => done(true);
      no.onclick = () => done(false);
      modal.classList.add("open");
    });
  };
  // v1.9.21: big warning before the myUplink control beta is switched on.
  NP.confirmMyuplinkBeta = function () {
    return new Promise((resolve) => {
      const modal = document.getElementById("myuplinkBetaModal");
      if (!modal) return resolve(false);
      const yes = document.getElementById("btnMuBetaYes");
      const no = document.getElementById("btnMuBetaNo");
      const done = (val) => {
        modal.classList.remove("open");
        yes.onclick = null;
        no.onclick = null;
        resolve(val);
      };
      yes.onclick = () => done(true);
      no.onclick = () => done(false);
      modal.classList.add("open");
    });
  };
  function renderDirectPumpControls() {
    const { state, t, api, escapeHtml, deepClone, showToast } = NP;
    const ps = (state.config && state.config.pump_settings) || {};
    const prof = (state.config && state.config.pump_profile) || {};
    const systemsCount = Math.max(1, Math.min(4, Number(prof.climate_systems || 1)));
    const stepSize = Number((state.config.safety && state.config.safety.offset_step) || 1);

    const tiles = [
      {
        key: "heat_curve_s1",
        title: t("dial_curve_s1"),
        val: ps.heat_curve_s1 ?? 7,
        step: 1,
        min: 1,
        max: 15,
        digits: 0,
        unit: "",
        hint: t("dial_curve_hint"),
      },
      {
        key: "base_offset_s1",
        title: t("dial_offset_s1"),
        val: ps.base_offset_s1 ?? 0,
        step: stepSize,
        min: -10,
        max: 10,
        digits: stepSize < 1 ? 1 : 0,
        unit: " K",
        plusSign: true,
        hint: t("dial_offset_hint"),
      },
      {
        key: "stop_heating_outdoor_c",
        title: t("dial_stop_heat"),
        val: ps.stop_heating_outdoor_c ?? 17,
        step: 1,
        min: 5,
        max: 30,
        digits: 0,
        unit: " °C",
        hint: t("dial_stop_heat_hint"),
      },
      {
        key: "stop_additive_outdoor_c",
        title: t("dial_stop_add"),
        val: ps.stop_additive_outdoor_c ?? 5,
        step: 1,
        min: -25,
        max: 20,
        digits: 0,
        unit: " °C",
        hint: t("dial_stop_add_hint"),
      },
      {
        key: "min_supply_s1_c",
        title: t("dial_min_supply"),
        val: ps.min_supply_s1_c ?? 20,
        step: 1,
        min: 10,
        max: 50,
        digits: 0,
        unit: " °C",
        hint: t("dial_min_supply_hint"),
      },
      {
        key: "max_supply_s1_c",
        title: t("dial_max_supply"),
        val: ps.max_supply_s1_c ?? 55,
        step: 1,
        min: 25,
        max: 80,
        digits: 0,
        unit: " °C",
        hint: t("dial_max_supply_hint"),
      },
    ];

    for (let z = 2; z <= systemsCount; z++) {
      tiles.push(
        {
          key: `heat_curve_s${z}`,
          title: t(`dial_curve_s${z}`),
          val: ps[`heat_curve_s${z}`] ?? 5,
          step: 1,
          min: 1,
          max: 15,
          digits: 0,
          unit: "",
          hint: t(`dial_curve_s${z}_hint`),
        },
        {
          key: `base_offset_s${z}`,
          title: t(`dial_offset_s${z}`),
          val: ps[`base_offset_s${z}`] ?? 0,
          step: 1,
          min: -10,
          max: 10,
          digits: 0,
          unit: " K",
          plusSign: true,
          hint: t(`dial_offset_s${z}_hint`),
        }
      );
    }

    // v1.9.18: settings that live in the pump are changed by hand only,
    // behind a confirmation, and only on F-series via NibeGW in active
    // mode. Elsewhere the tile shows the pump's value read-only.
    const ents = (state.config && state.config.entities) || {};
    const cm = (state.writeSafety && state.writeSafety.control_mode) || {};
    const isNibegw = (cm.connection || prof.connection_type) === "nibegw" && !cm.s_beta;
    const isActive = state.config.operation_mode === "active";
    tiles.forEach((item) => {
      const ek = MANUAL_ENTITY_FOR_PS[item.key];
      if (!ek) return;
      item.manualKey = ek;
      if (!ents[ek]) item.lock = t("dial_lock_unmapped");
      else if (!isNibegw) item.lock = t("dial_lock_monitor");
      else if (!isActive) item.lock = t("dial_lock_sim");
    });

    const container = document.getElementById("directPumpControls");
    container.innerHTML = tiles
      .map((item) => {
        const num = Number(item.val);
        const sign = item.plusSign && num > 0 ? "+" : "";
        const dis = item.lock ? " disabled" : "";
        const hint = item.lock ? item.lock : item.hint;
        return `
        <div class="dial-tile${item.manualKey ? " dial-tile-pump" : ""}${item.lock ? " is-locked" : ""}">
          <div class="dial-tile-head">
            <span class="dial-tile-title">${escapeHtml(item.title)}</span>
          </div>
          <div class="dial-tile-body">
            <span class="dial-big-value">${escapeHtml(sign + num.toFixed(item.digits) + item.unit)}</span>
            <div class="stepper-capsule">
              <button type="button" class="step-btn" data-ps-key="${escapeHtml(item.key)}" data-ps-delta="${-item.step}" data-ps-min="${item.min}" data-ps-max="${item.max}"${dis}>−</button>
              <span class="step-divider"></span>
              <button type="button" class="step-btn" data-ps-key="${escapeHtml(item.key)}" data-ps-delta="${item.step}" data-ps-min="${item.min}" data-ps-max="${item.max}"${dis}>+</button>
            </div>
          </div>
          <div class="dial-tile-hint">${item.manualKey ? `<span class="pump-tag">${escapeHtml(t("dial_pump_tag"))}</span> ` : ""}${escapeHtml(hint)}</div>
        </div>`;
      })
      .join("");

    container.querySelectorAll("[data-ps-key]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const key = btn.dataset.psKey;
        const delta = Number(btn.dataset.psDelta);
        const minV = Number(btn.dataset.psMin);
        const maxV = Number(btn.dataset.psMax);
        const cur = Number((state.config.pump_settings && state.config.pump_settings[key]) ?? 0);
        const next = Math.max(minV, Math.min(maxV, Math.round((cur + delta) * 10) / 10));
        if (next === cur) return;

        const manualKey = MANUAL_ENTITY_FOR_PS[key];
        if (manualKey) {
          const tile = tiles.find((x) => x.key === key) || {};
          const fmtV = (v) => `${Number(v).toFixed(tile.digits || 0)}${tile.unit || ""}`;
          const ok = await NP.confirmPumpChange(tile.title || key, fmtV(cur), fmtV(next));
          if (!ok) return;
          try {
            const res = await api("pump_setting", "POST", { key: manualKey, value: next, confirm: true });
            if (res.config && res.config.pump_settings) {
              state.config.pump_settings = res.config.pump_settings;
              if (state.savedConfigSnapshot) state.savedConfigSnapshot.pump_settings = deepClone(res.config.pump_settings);
            }
            state.logs = res.logs || state.logs;
            const r = res.result || {};
            showToast((state.lang === "en" ? r.message_en : r.message_sv) || t("dial_saved"));
          } catch (err) {
            console.warn("Pump setting failed:", err);
            showToast(t("dial_save_failed"));
          }
          renderDirectPumpControls();
          NP.drawCurvePreviewChart();
          NP.renderLiveViews();
          return;
        }

        state.config.pump_settings = state.config.pump_settings || {};
        state.config.pump_settings[key] = next;
        renderDirectPumpControls();
        NP.drawCurvePreviewChart();

        try {
          const res = await api("config", "POST", { pump_settings: { [key]: next } });
          state.config.pump_settings = res.config.pump_settings;
          if (state.savedConfigSnapshot) {
            state.savedConfigSnapshot.pump_settings = deepClone(res.config.pump_settings);
          }
          state.telemetry = res.telemetry || state.telemetry;
          state.evaluation = res.evaluation || state.evaluation;
          state.logs = res.logs || state.logs;
          NP.renderLiveViews();
        } catch (err) {
          // P2-16: rollback the locally shown value so the UI never lies
          // about a value the server did not accept.
          console.warn("Direct pump control failed:", err);
          state.config.pump_settings[key] = cur;
          renderDirectPumpControls();
          NP.drawCurvePreviewChart();
          showToast(t("dial_save_failed"));
        }
      });
    });
  }

  // ------------------------------------------------------------------
  // Module Live Badges + Unified Hot Water & Clear 7-Day VV-AI View
  // ------------------------------------------------------------------
  function renderModuleBadgesAndHwView() {
    const { state, t, fmt, hwModeName, escapeHtml } = NP;
    const c = state.config || {};
    const ev = state.evaluation || {};
    const tel = state.telemetry || {};

    const setBadge = (id, isOn, textWhenOn) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.classList.toggle("is-active", Boolean(isOn));
      el.textContent = isOn ? textWhenOn : t("badge_off");
    };

    const indOff = Number((ev.indoor && ev.indoor.offset_s1) || 0);
    setBadge("badgeIndoorLive", c.indoor && c.indoor.enabled, `${t("badge_active")} • ${indOff >= 0 ? "+" : ""}${fmt(indOff, 1)} K`);

    const weaOff = Number((ev.weather && ev.weather.offset) || 0);
    setBadge("badgeWeatherLive", c.weather && c.weather.enabled, `${t("badge_active")} • ${weaOff >= 0 ? "+" : ""}${fmt(weaOff, 1)} K`);

    const priOff = Number((ev.price && ev.price.offset) || 0);
    setBadge("badgePriceLive", c.price && c.price.enabled, `${t("badge_active")} • ${priOff >= 0 ? "+" : ""}${fmt(priOff, 1)} K`);

    const guardOn = Boolean(c.safety && c.safety.heater_guard_enabled);
    const guardTriggered = Boolean(ev.combined && ev.combined.heater_guard_active);
    setBadge("badgeSafetyLive", guardOn, guardTriggered ? t("lbl_heater_guard") : `${t("badge_active")}`);

    const hw = ev.hotwater || {};
    setBadge("badgeHwLive", c.hotwater && c.hotwater.enabled, `${t("badge_active")} • ${hwModeName(hw.demand_mode || "normal")}`);

    const fan = ev.fan || {};
    setBadge("badgeFanLive", c.fan && c.fan.enabled, `${t("badge_active")} • ${fan.target_speed || "normal"}`);

    const rmu = ev.rmu40 || {};
    setBadge("badgeRmuLive", rmu.enabled, `${t("badge_active")} • ${rmu.mode === "nibegw_udp" ? "UDP" : "HA"}`);

    const renderStrip = (id, tiles) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.innerHTML = tiles
        .map(
          (item) => `
          <div class="live-mini-box">
            <div class="live-mini-label">${escapeHtml(item.label)}</div>
            <div class="live-mini-val ${escapeHtml(item.cls || "")}">${escapeHtml(item.val)}</div>
            ${item.sub ? `<div class="live-mini-sub">${escapeHtml(item.sub)}</div>` : ""}
          </div>`
        )
        .join("");
      NP.queueStripBalance();
    };

    const indRes = ev.indoor || {};
    const devPct = indRes.deviation_pct;
    const dmUnmeasured = tel.degree_minutes !== null && tel.degree_minutes !== undefined && tel.degree_minutes_is_measured === false;
    const dmDisplayVal = dmUnmeasured ? `~${fmt(tel.degree_minutes, 0, " GM")}` : fmt(tel.degree_minutes, 0, " GM");
    const dmUnmeasuredSub = dmUnmeasured
      ? (state.lang === "en" ? "Write register (unmeasured)" : "Skrivregister (omätt)")
      : "";
    renderStrip("indoorLiveStrip", [
      { label: state.lang === "en" ? "Indoor Temp S1" : "Inomhustemperatur", val: fmt(tel.indoor_temp_s1, 2, " °C"), sub: `${t("lbl_target_short")}: ${fmt(indRes.target_s1 ?? (c.indoor && c.indoor.target_s1), 1, " °C")}`, cls: "accent" },
      { label: state.lang === "en" ? "Deviation" : "Avvikelse", val: devPct !== null && devPct !== undefined ? `${devPct >= 0 ? "+" : ""}${fmt(devPct, 1)} %` : "—", cls: devPct !== null && Math.abs(devPct) > 2 ? "amber" : "" },
      { label: state.lang === "en" ? "Curve Offset" : "Kurvjustering", val: `${indOff >= 0 ? "+" : ""}${fmt(indOff, 2)} K`, cls: indOff > 0 ? "amber" : indOff < 0 ? "green" : "" },
      { label: t("kpi_outdoor"), val: fmt(tel.outdoor_temp, 1, " °C") },
      { label: t("kpi_degree_min"), val: dmDisplayVal, sub: dmUnmeasuredSub, cls: dmUnmeasured ? "amber" : "" },
    ]);
    const blockedZones = (ev.combined && ev.combined.curve_blocked_zones) || [];
    if (blockedZones.length) {
      const indoorEl = document.getElementById("indoorLiveStrip");
      if (indoorEl) {
        indoorEl.insertAdjacentHTML(
          "beforeend",
          `<div class="live-mini-box">
            <div class="live-mini-label">${escapeHtml(t("lbl_room_sensor_zone"))}</div>
            <div class="live-mini-val amber">${escapeHtml(blockedZones.map((z) => `S${z}`).join(", "))}</div>
            <div class="live-mini-sub">${escapeHtml(t("room_sensor_blocks_curve"))}</div>
          </div>`
        );
      }
    }

    const combRes = ev.combined || {};
    renderStrip("safetyLiveStrip", [
      { label: t("lbl_total_offset"), val: `${Number(combRes.offset_s1 || 0) >= 0 ? "+" : ""}${fmt(combRes.offset_s1, 1)} K`, cls: "accent" },
      { label: t("kpi_degree_min"), val: dmDisplayVal, sub: dmUnmeasuredSub, cls: dmUnmeasured ? "amber" : "" },
      { label: state.lang === "en" ? "Aux Heater" : "Elpatron just nu", val: fmt(tel.heater_power, 1, " kW"), cls: Number(tel.heater_power || 0) > 0.1 ? "red" : "green" },
    ]);

    const wRes = ev.weather || {};
    renderStrip("weatherLiveStrip", [
      { label: state.lang === "en" ? "Outdoor Now" : "Ute just nu", val: fmt(tel.outdoor_temp, 1, " °C") },
      { label: `${t("lbl_forecast_short")} (+${(c.weather && c.weather.lookahead_hours) || 6}h)`, val: fmt(wRes.forecast_temp, 1, " °C"), cls: "accent" },
      { label: state.lang === "en" ? "Wind" : "Vindstyrka", val: fmt(wRes.forecast_wind, 1, " m/s") },
      { label: state.lang === "en" ? "Solar" : "Solinstrålning", val: fmt(wRes.forecast_solar_wm2, 0, " W/m²") },
      { label: t("lbl_weather_part"), val: `${weaOff >= 0 ? "+" : ""}${fmt(weaOff, 2)} K`, cls: weaOff !== 0 ? "amber" : "" },
    ]);

    const pRes = ev.price || {};
    const lvlColor = (lvl) => (String(lvl).includes("CHEAP") ? "green" : String(lvl).includes("EXPENSIVE") ? "red" : "");
    const formatPriceLevel = (lvl) => {
      const code = String(lvl || "NORMAL").toUpperCase();
      const isEn = state.lang === "en";
      if (code === "VERY_CHEAP") return isEn ? "Very cheap" : "Mycket billigt";
      if (code === "CHEAP") return isEn ? "Cheap" : "Billigt";
      if (code === "EXPENSIVE") return isEn ? "Expensive" : "Dyrt";
      if (code === "VERY_EXPENSIVE") return isEn ? "Very expensive" : "Mycket dyrt";
      if (code === "NORMAL") return isEn ? "Normal" : "Normalt";
      return code.replace(/_/g, " ");
    };
    renderStrip("priceLiveStrip", [
      { label: t("kpi_price_now"), val: pRes.current_price !== null && pRes.current_price !== undefined ? `${fmt(pRes.current_price, 2)} kr/kWh` : "—", cls: "accent" },
      { label: state.lang === "en" ? "Heat Price Level" : "Elprisnivå Värme", val: formatPriceLevel(pRes.heat_level), cls: lvlColor(pRes.heat_level) },
      { label: state.lang === "en" ? "HW Price Level" : "Elprisnivå VV", val: formatPriceLevel(pRes.hw_level), cls: lvlColor(pRes.hw_level) },
      { label: state.lang === "en" ? "Spread / Avg" : "Spridning / Snitt", val: pRes.spread !== undefined ? `${fmt(pRes.spread, 2)} / ${fmt(pRes.avg_price, 2)}` : "—" },
      { label: t("lbl_price_offset_k"), val: `${priOff >= 0 ? "+" : ""}${fmt(priOff, 2)} K` },
      // v1.9.15: show which price source is really used (short); the reason
      // another source was skipped goes in a full-width note under the strip.
      {
        label: state.lang === "en" ? "Price source" : "Priskälla",
        val: ({
          tibber_api: "Tibber",
          ha_sensor: state.lang === "en" ? "HA sensor" : "HA-sensor",
          spot_api: "elprisetjustnu.se",
          demo: state.lang === "en" ? "Demo prices" : "Demopriser",
          none: state.lang === "en" ? "No prices" : "Inga priser",
        })[pRes.source] || "—",
        sub: pRes.source === "spot_api" ? (state.lang === "en" ? "Spot price" : "Spotpris") : "",
      },
    ]);
    {
      const strip = document.getElementById("priceLiveStrip");
      let note = document.getElementById("priceSourceNote");
      const noteText = (state.lang === "en" ? pRes.source_note_en : pRes.source_note_sv) || "";
      if (strip && !note) {
        note = document.createElement("div");
        note.id = "priceSourceNote";
        note.className = "price-source-note";
        strip.insertAdjacentElement("afterend", note);
      }
      if (note) {
        note.textContent = noteText;
        note.hidden = !noteText;
      }
    }
    if (c.solar && c.solar.enabled) {
      const sol = ev.solar || {};
      const phaseKey = {
        active: "solar_storing",
        arming: "solar_arming",
        releasing: "solar_releasing",
        no_sensor: "solar_no_sensor",
      }[sol.phase] || "solar_idle";
      const priceTiles = document.getElementById("priceLiveStrip");
      if (priceTiles) {
        priceTiles.insertAdjacentHTML(
          "beforeend",
          `<div class="live-mini-box">
            <div class="live-mini-label">${escapeHtml(t("lbl_solar_export"))}</div>
            <div class="live-mini-val ${sol.active ? "green" : ""}">${escapeHtml(sol.export_w === null || sol.export_w === undefined ? "—" : `${fmt(sol.export_w, 0)} W`)}</div>
            <div class="live-mini-sub">${escapeHtml(t(phaseKey))}</div>
          </div>`
        );
      }
    }

    renderStrip("fanLiveStrip", [
      { label: "CO₂", val: fmt(tel.co2_ppm, 0, " ppm") },
      { label: state.lang === "en" ? "Humidity" : "Luftfuktighet", val: fmt(tel.humidity_rh, 0, " %") },
      { label: t("kpi_outdoor"), val: fmt(tel.outdoor_temp, 1, " °C") },
      { label: state.lang === "en" ? "Fan Mode" : "Fläktläge", val: fan.target_speed || "normal", cls: "accent" },
    ]);

    if (rmu.enabled) {
      const systemsCount = Math.max(1, Math.min(4, Number((c.pump_profile && c.pump_profile.climate_systems) || 1)));
      const rmuTiles = [];
      for (let z = 1; z <= systemsCount; z++) {
        const sEn = Boolean(rmu[`s${z}_enabled`]);
        const sVal = rmu[`s${z}_temp`];
        const sStat = rmu[`s${z}_status`];
        rmuTiles.push({
          label: `RMU-40 S${z}`,
          val: sEn ? fmt(sVal, 1, " °C") : t("badge_off"),
          cls: sStat === "ok" ? "green" : "",
        });
      }
      rmuTiles.push({
        label: state.lang === "en" ? "Transport" : "Metod",
        val: rmu.mode === "nibegw_udp" ? "NibeGW UDP" : "HA Register",
      });
      renderStrip("rmuLiveStrip", rmuTiles);
    } else {
      const rmuEl = document.getElementById("rmuLiveStrip");
      if (rmuEl) rmuEl.innerHTML = "";
    }

    // 1. Tank Live Status Card (Top-Right on Hot Water tab)
    const hwPanel = document.getElementById("hwLiveSummaryPanel");
    if (hwPanel) {
      const hwCfg = c.hotwater || {};
      const reason = state.lang === "en" ? hw.reason_en : hw.reason_sv;
      hwPanel.innerHTML = `
        <div class="kpi-grid" style="margin-bottom: 12px;">
          <div class="kpi-box">
            <div class="kpi-label">${escapeHtml(t("hw_top_label"))}</div>
            <div class="kpi-value">${escapeHtml(fmt(tel.hotwater_top, 1, " °C"))}</div>
            <div class="kpi-sub">${escapeHtml(t("hw_comfort_floor"))}: ${escapeHtml(fmt(hwCfg.min_comfort_temp_c ?? 42, 0, " °C"))}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">${escapeHtml(t("hw_charging_label"))}</div>
            <div class="kpi-value">${escapeHtml(fmt(tel.hotwater_charging, 1, " °C"))}</div>
            <div class="kpi-sub">Eko ${fmt(hwCfg.stop_temp_eco_c ?? 48, 0)}° • Norm ${fmt(hwCfg.stop_temp_normal_c ?? 52, 0)}° • Lyx ${fmt(hwCfg.stop_temp_lux_c ?? 58, 0)}°</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">${state.lang === "en" ? "Active HW Mode" : "Aktivt varmvattenläge"}</div>
            <div class="kpi-value">${escapeHtml(hwModeName(hw.demand_mode || "normal"))}</div>
            <div class="kpi-sub">${hw.target_temp_c ? `${escapeHtml(t("hw_target_temp"))}: ${escapeHtml(fmt(hw.target_temp_c, 0, " °C"))}` : (hwCfg.enabled ? t("hw_active_control") : t("badge_off"))}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">${state.lang === "en" ? "24h Hot Water Runtime" : "VV-drifttid senaste 24h"}</div>
            <div class="kpi-value">${escapeHtml(fmt(state.stats24h && state.stats24h.hotwater_hours_24h, 1, " h"))}</div>
            <div class="kpi-sub">${hwCfg.strategy === "vv_ai" ? t("hw_strategy_vvai") : t("hw_strategy_price")}</div>
          </div>
        </div>
        ${reason ? `<div class="info-box-section" style="margin-top: 0;">${escapeHtml(reason)}</div>` : ""}
      `;
    }

    // 2. Unified VV-AI 7-Day Human-Readable Schedule + 168h Chart (Only shown when strategy == "vv_ai"!)
    const vvaiCard = document.getElementById("chartCardVvAi");
    const dayGrid = document.getElementById("vvAiDayCardsGrid");
    const previewPill = document.getElementById("vvAiPreviewPill");
    const hwEnabled = Boolean(c.hotwater && c.hotwater.enabled);
    const isVvAi = !c.hotwater || (c.hotwater.strategy || "vv_ai") === "vv_ai";
    if (vvaiCard) {
      vvaiCard.style.display = isVvAi ? "block" : "none";
      vvaiCard.classList.toggle("vvai-preview-dim", !hwEnabled);
    }
    if (previewPill) {
      previewPill.style.display = !hwEnabled ? "inline-block" : "none";
      previewPill.textContent = t("vv_preview_off");
    }

    function formatContiguousHourRanges(hoursArr) {
      const sorted = Array.from(new Set(hoursArr)).sort((a, b) => a - b);
      if (!sorted.length) return "";
      const ranges = [];
      let start = sorted[0];
      let prev = sorted[0];
      for (let i = 1; i < sorted.length; i++) {
        if (sorted[i] === prev + 1) {
          prev = sorted[i];
        } else {
          ranges.push([start, (prev + 1) % 24]);
          start = sorted[i];
          prev = sorted[i];
        }
      }
      ranges.push([start, (prev + 1) % 24]);
      return ranges
        .map(([s, e]) => `${String(s).padStart(2, "0")}–${String(e).padStart(2, "0")}`)
        .join(", ");
    }

    if (isVvAi && dayGrid) {
      const vvai = ev.vv_ai || {};
      const wk = vvai.weekly_chart || [];
      const curHow = Number(vvai.current_hour_of_week ?? 0);
      const curDay = Math.floor(curHow / 24);
      const fullDayNames =
        state.lang === "en"
          ? ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
          : ["Måndag", "Tisdag", "Onsdag", "Torsdag", "Fredag", "Lördag", "Söndag"];

      let cardsHtml = "";
      for (let d = 0; d < 7; d++) {
        const slice = wk.slice(d * 24, (d + 1) * 24);
        const totalDrop = slice.reduce((acc, s) => acc + Number(s.profile_drop_c || 0), 0);
        const pct = Math.min(100, Math.round((totalDrop / 12.0) * 100));

        let levelLbl = t("vv_day_none");
        if (totalDrop >= 6.0) levelLbl = t("vv_usage_high");
        else if (totalDrop >= 3.0) levelLbl = t("vv_usage_med");
        else if (totalDrop >= 1.0) levelLbl = t("vv_usage_low");

        const peakHours = slice
          .filter((s) => Number(s.profile_drop_c || 0) >= 1.5)
          .sort((a, b) => Number(b.profile_drop_c) - Number(a.profile_drop_c))
          .slice(0, 2)
          .map((s) => s.hour_of_week % 24)
          .sort((a, b) => a - b)
          .map((h) => `${String(h).padStart(2, "0")}:00`);

        const cheapHours = slice.filter((s) => s.cheap_selected).map((s) => s.hour_of_week % 24);
        const planHours = slice.filter((s) => Number(s.mode || 0) > 0).map((s) => s.hour_of_week % 24);
        const chosenHours = cheapHours.length ? cheapHours : planHours;
        const maxPlanTemp = slice.reduce((m, s) => Math.max(m, Number(s.plan_temp_c || 0)), 0);

        let chargeText = t("vv_day_rest");
        let isChargingDay = false;
        if (chosenHours.length > 0 && maxPlanTemp > 0) {
          isChargingDay = hwEnabled;
          const rangeStr = formatContiguousHourRanges(chosenHours);
          chargeText = `⚡ ${rangeStr} → ${maxPlanTemp.toFixed(0)}°C`;
        }

        cardsHtml += `
          <div class="vvai-day-card ${d === curDay ? "is-today" : ""}">
            <div class="vvai-day-head">
              <span>${escapeHtml(fullDayNames[d])}</span>
              ${d === curDay ? `<span style="color: var(--accent); font-size: 11px;">● ${state.lang === "en" ? "Now" : "Nu"}</span>` : ""}
            </div>
            <div class="vvai-usage-bar-track">
              <div class="vvai-usage-bar-fill" style="width: ${pct}%;"></div>
            </div>
            <div class="vvai-day-meta">
              <div>${escapeHtml(levelLbl)}</div>
              <div style="margin-top: 3px;">${escapeHtml(t("vv_day_peaks"))}: <strong>${
                peakHours.length ? peakHours.map((h) => `<span class="nowrap">${escapeHtml(h)}</span>`).join(", ") : "—"
              }</strong></div>
            </div>
            <div class="vvai-charge-tag ${isChargingDay ? "" : "idle"}">${escapeHtml(chargeText)}</div>
          </div>`;
      }
      dayGrid.innerHTML = cardsHtml;
    }
  }

  // v1.9.13: summed aux-heater energy + electricity use per window.
  // Never show 0 as if it were a measurement: a missing window is
  // "Ej mätt". Consumption cards are shown only when data exists; a
  // missing external meter hides them silently (no warning, no demand
  // text). A warning is shown ONLY when the pump itself measures its
  // consumption (pump_self_measures_consumption) but the value is missing.
  const ENERGY_WINDOWS = [
    ["7d", "win_7d"],
    ["30d", "win_30d"],
    ["180d", "win_180d"],
    ["365d", "win_365d"],
  ];

  // v1.9.13: signed number, e.g. "+12.0 kWh" / "-3 kr". Returns null
  // when the value is missing — a missing diff is never shown as 0.
  function fmtSigned(val, digits, suffix) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return null;
    const n = Number(val);
    return (n >= 0 ? "+" : "") + n.toFixed(digits) + suffix;
  }

  function isNum(v) {
    return v !== null && v !== undefined && !Number.isNaN(Number(v));
  }

  function energyWindowCardHtml(labelKey, win) {
    const { t, fmt, escapeHtml } = NP;
    const w = win || {};
    const kwh = w.kwh;
    const total = Number(w.days_total || 0);
    const measured = Number(w.days_measured || 0);
    let val;
    let cost = "";
    const subs = [];
    if (!isNum(kwh)) {
      // Never show 0 as if it were a measurement.
      val = t("win_not_measured");
      subs.push(t("win_no_data"));
    } else {
      // Cost in kronor: shown only when the backend computed one.
      // cost_sek null -> kWh alone + "kostnad kunde inte beräknas".
      // A present but partial cost (cost_complete === false) is marked.
      if (isNum(w.cost_sek)) {
        val = `${fmt(kwh, 1)} kWh`;
        cost = `${fmt(w.cost_sek, 0)} kr`;
        if (w.cost_complete === false) subs.push(t("win_cost_partial"));
      } else {
        val = `${fmt(kwh, 1)} kWh`;
        subs.push(t("win_cost_unknown"));
      }
      if (w.complete === false && total > 0) {
        subs.push(t("win_measured_days").replace("{measured}", String(measured)).replace("{total}", String(total)));
      }
      // Comparison with the previous period: shown only when the
      // backend has diff data. Null diff fields -> no comparison at
      // all, never 0.
      if (isNum(w.diff_kwh)) {
        let diffTxt = fmtSigned(w.diff_kwh, 1, " kWh");
        if (isNum(w.diff_pct)) diffTxt += ` (${fmtSigned(w.diff_pct, 0, " %")})`;
        if (isNum(w.diff_cost_sek)) diffTxt += ` · ${fmtSigned(w.diff_cost_sek, 0, " kr")}`;
        subs.push(`${t("win_vs_prev")}: ${diffTxt}`);
        // P3-4 (review): a diff against an incomplete previous period
        // must say so — show its measured-day count, not just the diff.
        if (w.prev_complete === false && total > 0) {
          subs.push(
            t("win_prev_partial")
              .replace("{measured}", String(Number(w.prev_days_measured || 0)))
              .replace("{total}", String(total))
          );
        }
      }
    }
    return `
      <div class="kpi-box">
        <div class="kpi-label">${escapeHtml(t(labelKey))}</div>
        <div class="kpi-value" style="font-size: 17px;">${escapeHtml(val)}</div>
        ${cost ? `<div class="kpi-cost">${escapeHtml(cost)}</div>` : ""}
        ${subs.map((s) => `<div class="kpi-sub">${escapeHtml(s)}</div>`).join("")}
      </div>`;
  }

  // v1.9.16: show only windows that add information. A longer window
  // with the same measured days as a shorter one repeats the same
  // numbers, so it is left out until more history exists.
  function relevantWindows(wins) {
    let lastMeasured = -1;
    return ENERGY_WINDOWS.filter(([key], idx) => {
      const w = (wins && wins[key]) || {};
      const m = Number(w.days_measured || 0);
      if (idx === 0 || m > lastMeasured) {
        lastMeasured = m;
        return true;
      }
      return false;
    });
  }

  // v1.9.13: COP per window. Shown only when the pump reports it
  // (cop_available); a missing COP is hidden silently, never warned.
  function copWindowCardHtml(labelKey, win) {
    const { t, fmt, escapeHtml } = NP;
    const w = win || {};
    const total = Number(w.days_total || 0);
    const measured = Number(w.days_measured || 0);
    let val;
    const subs = [];
    if (!isNum(w.cop)) {
      val = t("win_not_measured");
      subs.push(t("win_no_data"));
    } else {
      val = fmt(w.cop, 2);
      if (isNum(w.heat_kwh) && isNum(w.elec_kwh)) {
        subs.push(
          t("cop_heat_elec")
            .replace("{heat}", fmt(w.heat_kwh, 0))
            .replace("{elec}", fmt(w.elec_kwh, 0))
        );
      }
      if (w.complete === false && total > 0) {
        subs.push(t("win_measured_days").replace("{measured}", String(measured)).replace("{total}", String(total)));
      }
    }
    return `
      <div class="kpi-box">
        <div class="kpi-label">${escapeHtml(t(labelKey))}</div>
        <div class="kpi-value" style="font-size: 17px;">${escapeHtml(val)}</div>
        ${subs.map((s) => `<div class="kpi-sub">${escapeHtml(s)}</div>`).join("")}
      </div>`;
  }

  function renderEnergyWindows() {
    const { state, t, escapeHtml } = NP;
    const st = state.stats24h || {};
    const card = document.getElementById("energyWindowsCard");
    if (!card) return;

    // --- Aux heater (pump's own measurement, register 43084) ---
    const heaterGrid = document.getElementById("heaterWindowsGrid");
    const heaterMapped = st.heater_power_mapped;
    const heaterWindows = st.heater_kwh_windows || null;
    const subEl = document.getElementById("energyWindowsSub");
    if (heaterGrid) {
      let html = `<div class="energy-win-group-label">${escapeHtml(t("heater_windows_title"))}</div>`;
      if (heaterMapped === false) {
        html += `<div class="energy-win-note is-warn">⚠️ ${escapeHtml(t("heater_not_mapped"))}</div>`;
      }
      if (heaterMapped === false) {
        // The warning above says it all; no empty "Ej mätt" cards.
      } else if (!heaterWindows) {
        html += `<div class="energy-win-note">${escapeHtml(t("win_no_data"))}</div>`;
      } else {
        html += `<div class="energy-win-grid">${relevantWindows(heaterWindows).map(([key, lbl]) => energyWindowCardHtml(lbl, heaterWindows[key])).join("")}</div>`;
      }
      heaterGrid.innerHTML = html;
    }
    if (subEl) {
      // v1.9.16: counter start + reset button (history itself is kept).
      const since = st.energy_counter_since;
      subEl.innerHTML =
        `<span>${escapeHtml(since ? t("energy_counting_from").replace("{date}", since) : t("energy_counting_all"))}</span> ` +
        `<button type="button" class="btn-link" data-energy-reset="today">${escapeHtml(t("energy_reset_btn"))}</button>` +
        (since ? ` · <button type="button" class="btn-link" data-energy-reset="all">${escapeHtml(t("energy_show_all_btn"))}</button>` : "");
    }

    // --- COP (pump efficiency). Shown only where the pump reports it:
    // cop_available true and at least one window with a COP value.
    // Missing COP is hidden silently — no warning, no demand text.
    const copGrid = document.getElementById("copWindowsGrid");
    if (copGrid) {
      const copWins = st.cop_windows || null;
      const hasCop =
        st.cop_available === true &&
        copWins &&
        ENERGY_WINDOWS.some(([key]) => {
          const w = copWins[key];
          return w && w.cop !== null && w.cop !== undefined && !Number.isNaN(Number(w.cop));
        });
      copGrid.innerHTML = hasCop
        ? `<div class="energy-win-group-label">${escapeHtml(t("cop_windows_title"))}</div>
          <div class="energy-win-grid">${ENERGY_WINDOWS.map(([key, lbl]) => copWindowCardHtml(lbl, copWins[key])).join("")}</div>`
        : "";
    }

    // --- Electricity use: house + pump. Silent hiding when unmeasured. ---
    const consGrid = document.getElementById("consumptionWindowsGrid");
    if (consGrid) {
      const hasData = (wins) =>
        wins && ENERGY_WINDOWS.some(([key]) => {
          const w = wins[key];
          return w && w.kwh !== null && w.kwh !== undefined && !Number.isNaN(Number(w.kwh));
        });
      let html = "";
      const houseWins = st.house_kwh_windows || null;
      const pumpWins = st.pump_kwh_windows || null;
      if (st.energy_compare_since && hasData(houseWins) && hasData(pumpWins)) {
        html += `<div class="energy-win-note">${escapeHtml(t("cons_compare_since").replace("{date}", st.energy_compare_since))}</div>`;
      }
      if (hasData(houseWins)) {
        html += `<div class="energy-win-group-label">${escapeHtml(t("cons_house"))}</div>
          <div class="energy-win-grid">${relevantWindows(houseWins).map(([key, lbl]) => energyWindowCardHtml(lbl, houseWins[key])).join("")}</div>`;
      }
      if (hasData(pumpWins)) {
        const selfNote = st.pump_energy_self_measured ? ` (${t("cons_pump_self")})` : "";
        html += `<div class="energy-win-group-label" style="margin-top: 12px;">${escapeHtml(t("cons_pump"))}${escapeHtml(selfNote)}</div>
          <div class="energy-win-grid">${relevantWindows(pumpWins).map(([key, lbl]) => energyWindowCardHtml(lbl, pumpWins[key])).join("")}</div>`;
      } else if (st.pump_self_measures_consumption === true && st.pump_power_mapped === false) {
        // Only a self-measuring pump earns a warning; a missing external
        // meter (e.g. F1245, which has no built-in metering) stays silent.
        html += `<div class="energy-win-note is-warn">⚠️ ${escapeHtml(t("cons_pump_self_missing"))}</div>`;
      }
      consGrid.innerHTML = html;
    }
  }

  function isProfileUnverified() {
    const { state } = NP;
    const prof = state.mappingProfile;
    if (prof && typeof prof.verified === "boolean") return !prof.verified;
    const connType = (state.config && state.config.pump_profile && state.config.pump_profile.connection_type) || "";
    return connType === "auto";
  }

  function renderAutoProfileBanner() {
    const { state, t } = NP;
    const banner = document.getElementById("autoProfileBanner");
    if (!banner) return;
    if (isProfileUnverified()) {
      const sharp = state.config && state.config.operation_mode === "active";
      banner.textContent = t("auto_profile_banner") + (sharp ? ` ${t("auto_profile_banner_sharp")}` : "");
      banner.classList.remove("hidden");
    } else {
      banner.textContent = "";
      banner.classList.add("hidden");
    }
    const modalWarn = document.getElementById("confirmActiveAutoWarn");
    if (modalWarn) {
      if (isProfileUnverified()) {
        modalWarn.textContent = t("auto_profile_banner");
        modalWarn.classList.remove("hidden");
      } else {
        modalWarn.textContent = "";
        modalWarn.classList.add("hidden");
      }
    }
  }

  function renderKpis() {
    const { state, t, fmt, hwModeName, escapeHtml } = NP;
    const tel = state.telemetry || {};
    const ev = state.evaluation || {};
    const st = state.stats24h || {};
    const pr = ev.price || {};
    const hw = ev.hotwater || {};
    const prof = state.config.pump_profile || {};

    const pumpSub = prof.pump_type === "ground" ? "GP1 (VB) / GP2 (KB)" : "GP1";
    const pumpVal =
      prof.pump_type === "ground"
        ? `${fmt(tel.supply_pump_speed, 0, "%")} / ${fmt(tel.brine_pump_speed, 0, "%")}`
        : fmt(tel.supply_pump_speed, 0, "%");

    // 6 clean, high-signal live KPI tiles (24h runtime summary moved cleanly to the 24h chart card!)
    const items = [
      {
        label: t("kpi_outdoor"),
        val: fmt(tel.outdoor_temp, 1, " °C"),
        sub:
          ev.weather && ev.weather.forecast_temp !== null
            ? `${t("lbl_forecast_short")}: ${fmt(ev.weather.forecast_temp, 1, " °C")}`
            : "",
      },
      {
        label: t("kpi_indoor"),
        val: fmt(tel.indoor_temp_s1, 1, " °C"),
        sub: `${t("lbl_target_short")}: ${fmt(state.config.indoor.target_s1, 1, " °C")}`,
      },
      {
        label: t("kpi_degree_min"),
        val: (tel.degree_minutes !== null && tel.degree_minutes !== undefined && tel.degree_minutes_is_measured === false)
          ? `~${fmt(tel.degree_minutes, 0, " GM")}`
          : fmt(tel.degree_minutes, 0, " GM"),
        sub:
          ((tel.degree_minutes !== null && tel.degree_minutes !== undefined && tel.degree_minutes_is_measured === false)
            ? `${state.lang === "en" ? "Write reg. (unmeasured)" : "Skrivreg. (omätt)"} • `
            : "") + `${t("lbl_curve_now_short")}: ${fmt(tel.current_offset_s1, 1, " K")}`,
      },
      { label: t("kpi_pumps_now"), val: pumpVal, sub: pumpSub },
      {
        label: t("kpi_price_now"),
        val: pr.current_price !== null && pr.current_price !== undefined ? `${fmt(pr.current_price, 2)} kr/kWh` : "—",
        sub: pr.avg_price ? `${pr.heat_level || ""} • Ø ${fmt(pr.avg_price, 2)} kr/kWh` : "",
      },
      {
        label: t("kpi_hotwater"),
        val: fmt(tel.hotwater_top, 1, " °C"),
        sub: `${hwModeName(hw.demand_mode || "normal")} (${hw.strategy === "vv_ai" ? "VV-AI" : t("lbl_price_part")})`,
      },
    ];

    // v1.9.13: COP 24h in the KPI row — only where the pump reports it
    // (cop_available true and a measured value). Otherwise the tile is
    // omitted silently; no warning, no placeholder.
    if (st.cop_available === true && st.cop_24h !== null && st.cop_24h !== undefined && !Number.isNaN(Number(st.cop_24h))) {
      items.push({
        label: t("cop_24h"),
        val: fmt(st.cop_24h, 2),
        sub: t("cop_24h_sub"),
      });
    }

    document.getElementById("kpiGrid").innerHTML = items
      .map(
        (it) => `
        <div class="kpi-box">
          <div class="kpi-label">${escapeHtml(it.label)}</div>
          <div class="kpi-value">${escapeHtml(it.val)}</div>
          <div class="kpi-sub">${escapeHtml(it.sub)}</div>
        </div>`
      )
      .join("");

    const histSub = document.getElementById("history24hSummarySub");
    if (histSub) {
      // E3: measured aux-heater energy (kWh/24h + kWh yesterday). Never
      // substitute the advisor's 3.0 kW rule-of-thumb for a measured value.
      const auxKwh = st.aux_heater_kwh_24h;
      let heaterKwhTxt = "";
      if (auxKwh !== null && auxKwh !== undefined && !Number.isNaN(Number(auxKwh))) {
        heaterKwhTxt = ` • ${t("heater_kwh_24h")}: ${fmt(auxKwh, 1, " kWh")}`;
      } else if (
        // P3-2 (review): no measured value, but the advisor's *3.0 kW
        // fallback exists (aux_heater_kwh_24h_estimated) — show it,
        // always marked "(uppskattat)". The old branch showed the
        // marker only when a measured number existed, which could
        // never happen (estimated === true ⟺ measured is null).
        st.aux_heater_kwh_24h_estimated !== null &&
        st.aux_heater_kwh_24h_estimated !== undefined &&
        !Number.isNaN(Number(st.aux_heater_kwh_24h_estimated))
      ) {
        heaterKwhTxt = ` • ${t("heater_kwh_24h")}: ${fmt(st.aux_heater_kwh_24h_estimated, 1, " kWh")} (${t("heater_kwh_est")})`;
      } else if (st.heater_power_mapped === false) {
        heaterKwhTxt = ` • ${t("heater_not_mapped")}`;
      }
      const days = (state.dailyHistory && state.dailyHistory.days) || [];
      // P3-5 (review): look yesterday up by date, not by index.
      // days[-2] assumed the last row is today, but the demo seed
      // ends yesterday and a real install may lack today's row early
      // in the morning — then "yesterday" was the day before.
      const yDate = new Date();
      yDate.setDate(yDate.getDate() - 1);
      const yStr = `${yDate.getFullYear()}-${String(yDate.getMonth() + 1).padStart(2, "0")}-${String(yDate.getDate()).padStart(2, "0")}`;
      const yesterday = days.find((d) => d.day === yStr) || null;
      const yKwh = yesterday ? yesterday.heater_kwh : null;
      let yTxt = "";
      if (yKwh !== null && yKwh !== undefined && !Number.isNaN(Number(yKwh))) {
        // Daily heater_kwh is measured only (heater_kwh_estimated is
        // always false by backend design) — no "(uppskattat)" marker
        // here; see P3-2.
        yTxt = ` • ${t("heater_kwh_yesterday")}: ${fmt(yKwh, 1, " kWh")}`;
      }
      histSub.textContent = `${t("kpi_starts_24h")}: ${st.compressor_starts_24h ?? 0} • ${t("kpi_runtime_24h")}: ${fmt(
        st.heating_hours_24h,
        1,
        "h"
      )} / ${fmt(st.hotwater_hours_24h, 1, "h")} • ${t("lbl_heater_24h_short")}: ${fmt(st.heater_hours_24h, 1, "h")}${heaterKwhTxt}${yTxt}`;
    }

    const distEl = document.getElementById("runtimeDistBar");
    if (distEl) {
      const heatH = Math.max(0, Number(st.heating_hours_24h || 0));
      const hwH = Math.max(0, Number(st.hotwater_hours_24h || 0));
      const heaterH = Math.max(0, Number(st.heater_hours_24h || 0));
      const totH = Math.max(24.0, heatH + hwH);
      const heatPct = Math.round((heatH / totH) * 100);
      const hwPct = Math.round((hwH / totH) * 100);
      const idlePct = Math.max(0, 100 - heatPct - hwPct);
      // P3-19: heater is a subset of heating/HW time, so it must not be
      // stacked into the 100% bar — it gets its own thin red track below.
      const heaterPct = Math.round((heaterH / 24) * 100);
      distEl.innerHTML = `
        <div class="runtime-dist-track">
          ${heatPct > 0 ? `<div class="runtime-dist-heat" style="width: ${heatPct}%;"></div>` : ""}
          ${hwPct > 0 ? `<div class="runtime-dist-hw" style="width: ${hwPct}%;"></div>` : ""}
        </div>
        <div class="runtime-dist-labels">
          <span><i class="legend-swatch" style="background: #ff9f0a; width: 9px; height: 9px;"></i> ${escapeHtml(t("dist_heat"))}: <strong>${heatPct}%</strong> (${fmt(heatH, 1, "h")})</span>
          <span><i class="legend-swatch" style="background: #30d158; width: 9px; height: 9px;"></i> ${escapeHtml(t("dist_hw"))}: <strong>${hwPct}%</strong> (${fmt(hwH, 1, "h")})</span>
          <span><i class="legend-swatch" style="background: rgba(142,150,168,0.4); width: 9px; height: 9px;"></i> ${escapeHtml(t("dist_idle"))}: <strong>${idlePct}%</strong></span>
        </div>
        <div class="runtime-dist-track" style="height: 6px; margin-top: 6px;">
          ${heaterPct > 0 ? `<div class="runtime-dist-heater" style="width: ${heaterPct}%;"></div>` : ""}
        </div>
        <div class="runtime-dist-labels">
          <span><i class="legend-swatch" style="background: #ff453a; width: 9px; height: 9px;"></i> ${escapeHtml(t("dist_heater"))}: <strong>${heaterPct}%</strong> (${fmt(heaterH, 1, "h")})</span>
        </div>`;
    }
    renderEnergyWindows();
  }

  function renderDiagnostics() {
    const { state, t, escapeHtml } = NP;
    const diag = (state.evaluation && state.evaluation.diagnostics) || {};
    const alerts = diag.alerts || [];

    const healthEl = document.getElementById("diagHealthGrid");
    if (healthEl && state.config) {
      const activeDefs = NP.getActiveEntityDefs ? NP.getActiveEntityDefs() : [];
      const mappedCnt = activeDefs.filter(([, ek]) => Boolean((state.config.entities[ek] || "").trim())).length;
      const vvaiProf = (state.evaluation && state.evaluation.vv_ai && state.evaluation.vv_ai.profile_168) || [];
      const learnedSlots = vvaiProf.filter((v) => Number(v) > 0.2).length;
      const tz = (state.config.location && state.config.location.time_zone) || state.haInfo.time_zone || "Europe/Stockholm";

      const healthTiles = [
        {
          label: t("hlth_ha_conn"),
          val: state.haInfo.connected ? "Online" : "Simulator",
          sub: state.haInfo.location_name || state.haInfo.connection_mode || "Demo",
        },
        {
          label: t("hlth_tz"),
          val: tz,
          sub: state.lang === "en" ? "Synced for VV-AI & spot prices" : "Synkad för VV-AI & elpris",
        },
        {
          label: t("hlth_entities"),
          val: `${mappedCnt} / ${activeDefs.length}`,
          sub: t("ent_connected_count"),
        },
        {
          label: t("hlth_vvai"),
          val: `${learnedSlots} / 168 h`,
          sub: state.lang === "en" ? "Hours with recorded usage" : "Veckotimmar med registrerat tapp",
        },
      ];
      const telNow = state.telemetry || {};
      const hasPumpPwr = telNow.pump_power_kw !== null && telNow.pump_power_kw !== undefined;
      const hasHousePwr = telNow.house_power_kw !== null && telNow.house_power_kw !== undefined;
      if (hasPumpPwr || hasHousePwr) {
        const isEn = state.lang === "en";
        let pVal = "";
        let pSub = "";
        const hasDualPumpMeters =
          telNow.pump_power_1_kw !== null &&
          telNow.pump_power_1_kw !== undefined &&
          telNow.pump_power_2_kw !== null &&
          telNow.pump_power_2_kw !== undefined;
        const meterSplit = hasDualPumpMeters
          ? `M1: ${NP.fmt(telNow.pump_power_1_kw, 2)} + M2: ${NP.fmt(telNow.pump_power_2_kw, 2)} kW`
          : "";
        if (hasPumpPwr && hasHousePwr) {
          const otherKw = Math.max(0, Number(telNow.house_power_kw) - Number(telNow.pump_power_kw));
          pVal = `Pump: ${NP.fmt(telNow.pump_power_kw, 2)} kW`;
          pSub = isEn
            ? `House net: ${NP.fmt(telNow.house_power_kw, 1)} kW · Other: ${NP.fmt(otherKw, 1)} kW${meterSplit ? " · " + meterSplit : ""}`
            : `Hus netto: ${NP.fmt(telNow.house_power_kw, 1)} kW · Övrigt: ${NP.fmt(otherKw, 1)} kW${meterSplit ? " · " + meterSplit : ""}`;
        } else if (hasPumpPwr) {
          pVal = `Pump: ${NP.fmt(telNow.pump_power_kw, 2)} kW`;
          pSub = hasDualPumpMeters
            ? meterSplit
            : isEn
            ? "Dedicated heat pump meter"
            : "Separat pump-elmätare (Shelly / EM)";
        } else {
          pVal = `${NP.fmt(telNow.house_power_kw, 2)} kW`;
          pSub = isEn ? "Total house meter (Pulse / P1)" : "Husets totalmätare (Pulse / P1)";
        }
        healthTiles.push({
          label: isEn ? "Live Power" : "Effekt just nu",
          val: pVal,
          sub: pSub,
        });
      }
      healthEl.classList.toggle("health-grid-5", healthTiles.length === 5);
      healthEl.innerHTML = healthTiles
        .map(
          (h) => `
          <div class="kpi-box">
            <div class="kpi-label">${escapeHtml(h.label)}</div>
            <div class="kpi-value health-kpi-val">${escapeHtml(h.val)}</div>
            <div class="kpi-sub">${escapeHtml(h.sub)}</div>
          </div>`
        )
        .join("");
    }

    // P1-6: config_warnings from bootstrap / live state — previously
    // exposed by the backend but never stored or shown anywhere.
    const warnEl = document.getElementById("configWarningsList");
    if (warnEl) {
      // v1.9.17: writes the pump did not take are shown with the config
      // warnings, newest first, in the user's language.
      const ws = state.writeSafety || {};
      const verifyWarnings = (ws.verify_failures || [])
        .slice()
        .reverse()
        .map((f) => (state.lang === "en" ? f.message_en : f.message_sv) || "");
      const foreignWarnings = (ws.foreign_changes || [])
        .filter((f) => Number(f.ts || 0) * 1000 > Date.now() - 24 * 3600 * 1000)
        .slice()
        .reverse()
        .map((f) => (state.lang === "en" ? f.message_en : f.message_sv) || "");
      const warnings = [...foreignWarnings.filter(Boolean), ...verifyWarnings.filter(Boolean), ...(state.configWarnings || [])];
      if (!warnings.length) {
        warnEl.innerHTML = `<div style="color: var(--green); font-size: 13.5px;">✓ ${escapeHtml(t("config_warnings_none"))}</div>`;
      } else {
        warnEl.innerHTML = warnings
          .map((w) => `<div class="alert-item alert-warning">${escapeHtml(String(w))}</div>`)
          .join("");
      }
    }

    const alertsEl = document.getElementById("diagAlertsList");    const ackCodes = ((state.config && state.config.safety && state.config.safety.acknowledged_alarm_codes) || []).filter(Boolean);
    const ackFooter = ackCodes.length
      ? `<div class="acked-codes-bar">
           <span>ℹ️ ${escapeHtml(t("lbl_acked_codes"))} <strong>${escapeHtml(ackCodes.join(", "))}</strong></span>
           <button type="button" class="btn btn-sm" id="btnClearAckAlarm">${escapeHtml(t("btn_clear_ack_alarm"))}</button>
         </div>`
      : "";
    if (!alerts.length) {
      alertsEl.innerHTML = `<div style="color: var(--green); font-size: 13.5px;">✓ ${escapeHtml(t("no_alerts"))}</div>${ackFooter}`;
    } else {
      alertsEl.innerHTML =
        alerts
          .map((a) => `<div class="alert-item alert-${escapeHtml(a.level || "warning")}">${escapeHtml(state.lang === "en" ? a.en : a.sv)}</div>`)
          .join("") + ackFooter;
    }

    const flt = state.logFilter || "all";
    const filteredLogs = (state.logs || []).filter((row) => {
      if (flt === "all") return true;
      const cat = String(row.category || "").toLowerCase();
      if (flt === "control") return ["control", "simulation", "price", "weather", "indoor"].includes(cat);
      if (flt === "hotwater") return cat === "hotwater";
      if (flt === "system") return ["config", "mode"].includes(cat);
      return true;
    });

    const tbody = document.getElementById("decisionLogBody");
    tbody.innerHTML = filteredLogs
      .map((row) => {
        const dObj = new Date(row.ts * 1000);
        const dateStr = dObj.toLocaleDateString(state.lang === "en" ? "en-GB" : "sv-SE", {
          day: "numeric",
          month: "short",
        });
        // 1.9.22: 24-hour clock in both languages, and the mode as words.
        const timeStr = dObj.toLocaleTimeString(state.lang === "en" ? "en-GB" : "sv-SE", { hour: "2-digit", minute: "2-digit", hour12: false });
        // The mode chip already says simulation; drop the repeated prefix.
        const msg = String((state.lang === "en" ? row.msg_en : row.msg_sv) || "").replace(/^\[(Simulering|Simulation)\]\s*/, "");
        const modeKey = `mode_${row.mode}`;
        const modeLbl = t(modeKey) !== modeKey ? t(modeKey) : row.mode;
        return `<tr><td style="white-space: nowrap;">${escapeHtml(dateStr + " " + timeStr)}</td><td><span class="chip nowrap">${escapeHtml(modeLbl)}</span></td><td class="log-msg">${escapeHtml(msg)}</td></tr>`;
      })
      .join("");
    const logNoteEl = document.getElementById("decisionLogNote");
    if (logNoteEl) logNoteEl.textContent = t("log_limit_note");
    renderDailyHistorySection();
  }

  function renderDailyHistorySection() {
    const { state, t, fmt, escapeHtml } = NP;
    const data = state.dailyHistory || { days: [], summary: {} };
    const days = data.days || [];
    const sum = data.summary || {};
    const prof = (state.config && state.config.pump_profile) || {};
    const ptype = prof.pump_type || "ground";
    const boreholes = Number(prof.boreholes || 1);
    const hasHole2 =
      ptype === "ground" &&
      boreholes >= 2 &&
      days.some((d) => d.brine_in_2_avg !== null && d.brine_in_2_avg !== undefined);
    const isEn = state.lang === "en";

    const kpiEl = document.getElementById("dailySummaryKpis");
    if (kpiEl) {
      const kpis = [];
      if (ptype === "ground") {
        const hole2Str =
          hasHole2 && sum.min_brine_in_2 !== null && sum.min_brine_in_2 !== undefined
            ? ` · ${isEn ? "Hole 2" : "Hål 2"}: ${fmt(sum.min_brine_in_2, 1)}°`
            : "";
        kpis.push({
          label: isEn ? "Borehole Min (In / Out)" : "Borrhål Min (In / Ut)",
          val: `${fmt(sum.min_brine_in, 1)} / ${fmt(sum.min_brine_out, 1)} °C`,
          sub: `${isEn ? "Period" : "Period"}: ${sum.total_days || 0} ${isEn ? "days" : "dygn"}${hole2Str}`,
        });
        kpis.push({
          label: isEn ? "Mean ΔT (Brine / Heating)" : "Snitt ΔT (KB / VB)",
          val: `${fmt(sum.avg_kb_dt, 1)} / ${fmt(sum.avg_vb_dt, 1)} K`,
          sub: isEn
            ? `Outdoor avg ${fmt(sum.avg_outdoor, 1)} °C (min ${fmt(sum.min_outdoor, 1)} °C)`
            : `Utesnitt ${fmt(sum.avg_outdoor, 1)} °C (min ${fmt(sum.min_outdoor, 1)} °C)`,
        });
      } else {
        kpis.push({
          label: isEn ? "Outdoor (Avg / Min)" : "Utetemp (Snitt / Min)",
          val: `${fmt(sum.avg_outdoor, 1)} / ${fmt(sum.min_outdoor, 1)} °C`,
          sub: `${isEn ? "Period" : "Period"}: ${sum.total_days || 0} ${isEn ? "days" : "dygn"}`,
        });
        kpis.push({
          label: isEn ? "Mean Heating ΔT" : "Snitt ΔT Värmebärare",
          val: `${fmt(sum.avg_vb_dt, 1)} K`,
          sub: isEn ? "During heating cycles" : "Under värmedrift",
        });
      }
      kpis.push({
        label: isEn ? "Runtime (Heat / HW / Aux)" : "Drifttid (Värme / VV / El)",
        val: `${fmt(sum.total_heating_hours, 0)}h / ${fmt(sum.total_hotwater_hours, 0)}h`,
        sub: (() => {
          const base = isEn
            ? `Aux heater: ${fmt(sum.total_heater_hours, 1)} h · ${Number(sum.total_starts || 0)} starts`
            : `Elpatron: ${fmt(sum.total_heater_hours, 1)} h · ${Number(sum.total_starts || 0)} starter`;
          // E3: summed measured aux-heater energy over the shown period.
          const measured = days.filter((d) => d.heater_kwh !== null && d.heater_kwh !== undefined);
          if (!measured.length) {
            return (state.stats24h && state.stats24h.heater_power_mapped === false)
              ? `${base} · ${t("heater_not_mapped")}`
              : base;
          }
          const totalKwh = measured.reduce((acc, d) => acc + Number(d.heater_kwh || 0), 0);
          // P3-2 (review): daily heater_kwh is measured only — the
          // "(uppskattat)" marker could never appear here, so it is
          // gone. Only the 24h KPI shows an estimate (marked).
          return `${base} · ${t("heater_kwh_period")}: ${fmt(totalKwh, 1)} kWh`;
        })(),
      });
      const savTxt =
        sum.price_saving_pct !== null && sum.price_saving_pct !== undefined && sum.price_saving_pct > 0
          ? `${isEn ? "Run price" : "Körpris"} −${fmt(sum.price_saving_pct, 1)}% (${fmt(sum.avg_price_run, 2)} vs ${fmt(sum.avg_price, 2)} kr)`
          : `${isEn ? "Avg spot" : "Snitt elpris"}: ${fmt(sum.avg_price, 2)} kr/kWh`;
      const hasPumpKwhSum = sum.total_pump_kwh !== null && sum.total_pump_kwh !== undefined;
      const pumpKwhLine = hasPumpKwhSum
        ? ` · ${fmt(sum.total_pump_kwh, 0)} kWh${
            sum.total_pump_cost_sek !== null && sum.total_pump_cost_sek !== undefined
              ? ` (${fmt(sum.total_pump_cost_sek, 0)} kr)`
              : ""
          }`
        : "";
      kpis.push({
        label: isEn ? "Price & Database" : "Elpris & Databas",
        val: `${fmt(sum.db_size_kb, 1)} KB`,
        sub: savTxt + pumpKwhLine,
      });
      kpiEl.innerHTML = kpis
        .map(
          (k) => `
          <div class="kpi-box">
            <div class="kpi-label">${escapeHtml(k.label)}</div>
            <div class="kpi-value" style="font-size: 17px;">${escapeHtml(k.val)}</div>
            <div class="kpi-sub">${escapeHtml(k.sub)}</div>
          </div>`
        )
        .join("");
    }

    const legEl = document.getElementById("dailyChartLegend");
    if (legEl) {
      const legItems = [];
      if (ptype === "ground") {
        legItems.push(`<span class="legend-item"><span class="legend-line" style="background: #38bdf8;"></span>${escapeHtml(isEn ? "Brine In" : "KB In")}</span>`);
        legItems.push(`<span class="legend-item"><span class="legend-line" style="background: #60a5fa;"></span>${escapeHtml(isEn ? "Brine Out" : "KB Ut")}</span>`);
        if (hasHole2) {
          legItems.push(`<span class="legend-item"><span class="legend-line" style="background: #2dd4bf;"></span>${escapeHtml(isEn ? "Hole 2 In" : "Hål 2 In")}</span>`);
        }
      } else {
        legItems.push(`<span class="legend-item"><span class="legend-line" style="background: #ff9f0a;"></span>${escapeHtml(isEn ? "Supply Avg" : "Framledning")}</span>`);
      }
      legItems.push(`<span class="legend-item"><span class="legend-line" style="background: #bf5af2;"></span>${escapeHtml(isEn ? "Outdoor Avg" : "Utetemp snitt")}</span>`);
      legItems.push(`<span class="legend-item"><span class="legend-swatch" style="background: rgba(48,209,88,0.4);"></span>${escapeHtml(isEn ? "Compressor h" : "Kompressor h")}</span>`);
      legItems.push(`<span class="legend-item"><span class="legend-swatch" style="background: rgba(255,69,58,0.65);"></span>${escapeHtml(isEn ? "Aux heater h" : "Elpatron h")}</span>`);
      legEl.innerHTML = legItems.join("");
    }

    const tblEl = document.getElementById("dailyHistoryTable");
    if (tblEl) {
      const thDay = escapeHtml(isEn ? "Date" : "Datum");
      const thOut = escapeHtml(isEn ? "Out (Avg/Min)" : "Ute (Snitt/Min)");
      const thSource = escapeHtml(ptype === "ground" ? (isEn ? "Brine (In/Out/Min)" : "KB (In/Ut/Min)") : (isEn ? "Supply Avg" : "Framledning"));
      const thDt = escapeHtml(ptype === "ground" ? "ΔT KB / VB" : "ΔT VB");
      const thRun = escapeHtml(isEn ? "Heat / HW / Aux" : "Värme / VV / El");
      const thStarts = escapeHtml(isEn ? "Starts" : "Starter");
      const thPrice = escapeHtml(isEn ? "Price (Avg/Run)" : "Elpris (Snitt/Drift)");

      const hasPumpKwhCol = days.some((d) => d.pump_kwh !== null && d.pump_kwh !== undefined);
      const hasHeaterKwhCol = days.some((d) => d.heater_kwh !== null && d.heater_kwh !== undefined);
      const recent = days.slice(-60).reverse();
      const rowsHtml = recent
        .map((d) => {
          const srcCell =
            ptype === "ground"
              ? `${fmt(d.brine_in_avg, 1)} / ${fmt(d.brine_out_avg, 1)}° (${fmt(d.brine_in_min, 1)}°)${
                  hasHole2 && d.brine_in_2_avg !== null && d.brine_in_2_avg !== undefined
                    ? ` · #2: ${fmt(d.brine_in_2_avg, 1)}°`
                    : ""
                }`
              : `${fmt(d.supply_avg, 1)} °C`;
          const dtCell =
            ptype === "ground" ? `${fmt(d.kb_dt_avg, 1)} / ${fmt(d.vb_dt_avg, 1)} K` : `${fmt(d.vb_dt_avg, 1)} K`;
          const pumpCell = hasPumpKwhCol
            ? `<td>${d.pump_kwh !== null && d.pump_kwh !== undefined ? escapeHtml(`${fmt(d.pump_kwh, 1)} kWh`) : "–"}</td>`
            : "";
          const heaterCell = hasHeaterKwhCol
            ? `<td>${d.heater_kwh !== null && d.heater_kwh !== undefined ? escapeHtml(`${fmt(d.heater_kwh, 1)} kWh`) : "–"}</td>`
            : "";
          return `<tr>
            <td style="white-space: nowrap;">${escapeHtml(d.day)}</td>
            <td>${escapeHtml(`${fmt(d.outdoor_avg, 1)} / ${fmt(d.outdoor_min, 1)} °C`)}</td>
            <td>${escapeHtml(srcCell)}</td>
            <td>${escapeHtml(dtCell)}</td>
            <td>${escapeHtml(`${fmt(d.heating_hours, 1)}h / ${fmt(d.hotwater_hours, 1)}h / ${fmt(d.heater_hours, 1)}h`)}</td>
            <td>${escapeHtml(String(d.compressor_starts || 0))}</td>
            <td>${escapeHtml(`${fmt(d.price_avg, 2)} / ${fmt(d.price_run_avg, 2)} kr`)}</td>
            ${pumpCell}
            ${heaterCell}
          </tr>`;
        })
        .join("");

      tblEl.innerHTML = `
        <thead>
          <tr><th>${thDay}</th><th>${thOut}</th><th>${thSource}</th><th>${thDt}</th><th>${thRun}</th><th>${thStarts}</th><th>${thPrice}</th>${hasPumpKwhCol ? "<th>Pump (kWh)</th>" : ""}${hasHeaterKwhCol ? `<th>${escapeHtml(isEn ? "Aux (kWh)" : "El (kWh)")}</th>` : ""}</tr>
        </thead>
        <tbody>${rowsHtml}</tbody>`;
      const noteEl = document.getElementById("dailyTableNote");
      if (noteEl) {
        // P3-2 (review): the "* = uppskattat" footnote is gone — daily
        // heater_kwh is measured only, so the marker could never appear.
        noteEl.textContent =
          days.length > 60
            ? t("daily_table_note")
            : t("daily_table_note_all").replace("{n}", String(days.length));
      }
    }
  }

  NP.renderAll = function renderAll() {
    const { state, t } = NP;
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      el.setAttribute("placeholder", t(el.dataset.i18nPlaceholder));
    });
    const prof = (state.config && state.config.pump_profile) || {};
    const showFan = prof.pump_type === "exhaust" || (prof.pump_type === "ground" && prof.has_flm);
    document.getElementById("navTabFan").style.display = showFan ? "inline-flex" : "none";
    if (!showFan && state.activeTab === "fan") {
      activateTab("overview");
    }
    NP.updateSaveBarVisibility();
    updateThemeButton();
    NP.renderLiveViews();
  };

  NP.renderLiveViews = function renderLiveViews() {
    const { state, t, fmt, hwModeName, escapeHtml } = NP;
    if (!state.config) return;
    const prof = state.config.pump_profile || {};
    document.getElementById("headerModelTitle").textContent = `NibePilot • ${prof.model_name || "Nibe"}`;
    document.getElementById("headerConnSubtitle").textContent = state.haInfo.connected
      ? `${t("subtitle_connected")} (${state.haInfo.location_name || ""})`
      : t("subtitle_demo");

    const curMode = state.config.operation_mode || "simulation";
    document.querySelectorAll("#modePills .mode-pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === curMode);
    });
    renderControlBadge(curMode);

    const ev = state.evaluation || {};
    const tel = state.telemetry || {};
    const alarmBanner = document.getElementById("nibeAlarmBanner");
    const alarmBannerText = document.getElementById("nibeAlarmBannerText");
    const btnAckAlarm = document.getElementById("btnAckAlarm");
    if (alarmBanner && alarmBannerText) {
      if (tel.alarm_active) {
        const atxt = tel.alarm_text || tel.alarm_code || "";
        const asrc = tel.alarm_entity ? ` (${tel.alarm_entity})` : "";
        alarmBannerText.textContent =
          state.lang === "en"
            ? `ACTIVE NIBE ALARM${asrc}: ${atxt} — Check your heat pump!`
            : `AKTIVT NIBE-LARM${asrc}: ${atxt} — Kontrollera värmepumpen!`;
        if (btnAckAlarm) {
          btnAckAlarm.style.display = tel.alarm_can_acknowledge ? "" : "none";
        }
        alarmBanner.classList.remove("hidden");
      } else {
        if (btnAckAlarm) btnAckAlarm.style.display = "none";
        alarmBanner.classList.add("hidden");
      }
    }
    // v1.9.22: an information message or defrost is shown calmly, not as an alarm.
    const noticeEl = document.getElementById("pumpNoticeBanner");
    if (noticeEl) {
      const ntxt = state.lang === "en" ? tel.pump_notice_en : tel.pump_notice_sv;
      if (!tel.alarm_active && tel.alarm_notice && ntxt) {
        noticeEl.textContent = `ℹ️ ${state.lang === "en" ? "Pump" : "Pumpen"}: ${ntxt}`;
        noticeEl.classList.remove("hidden");
      } else {
        noticeEl.classList.add("hidden");
      }
    }
    const comb = ev.combined || {};
    const hw = ev.hotwater || {};
    const pr = ev.price || {};
    const tot = comb.offset_s1 !== undefined ? comb.offset_s1 : 0;
    const isEn = state.lang === "en";
    const priceBit =
      pr.current_price !== null && pr.current_price !== undefined
        ? `${isEn ? "Price" : "Elpris"} ${fmt(pr.current_price, 2)} kr/kWh`
        : "";
    const shortParts = [
      `${isEn ? "Curve" : "Kurva"} ${tot >= 0 ? "+" : ""}${fmt(tot, 1)} K`,
      priceBit,
      `${t("lbl_hw_chip")} ${hwModeName(hw.demand_mode || "normal")}`,
    ].filter(Boolean);
    document.getElementById("decisionSummaryText").textContent = shortParts.join(" · ");
    // v1.9.17: "what is happening now" in plain language (from the backend).
    const nowEl = document.getElementById("decisionNowText");
    if (nowEl) {
      const nowTxt = (isEn ? ev.explain_en : ev.explain_sv) || "";
      nowEl.textContent = nowTxt;
      nowEl.hidden = !nowTxt;
    }

    const ind = (ev.indoor && ev.indoor.offset_s1) || 0;
    const wea = (ev.weather && ev.weather.offset) || 0;
    const pri = (ev.price && ev.price.offset) || 0;
    const baseOff =
      comb.base_offset_s1 !== undefined
        ? comb.base_offset_s1
        : (state.config.pump_settings && state.config.pump_settings.base_offset_s1) || 0;

    let chipsHtml = "";
    if (Math.abs(baseOff) >= 0.1) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_base_part"))}: ${baseOff >= 0 ? "+" : ""}${fmt(baseOff, 1)}</span>`;
    }
    if (state.config.indoor && state.config.indoor.enabled) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_indoor_part"))}: ${ind >= 0 ? "+" : ""}${fmt(ind, 1)}</span>`;
    }
    if (state.config.weather && state.config.weather.enabled) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_weather_part"))}: ${wea >= 0 ? "+" : ""}${fmt(wea, 1)}</span>`;
    }
    if (state.config.price && state.config.price.enabled) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_price_part"))}: ${pri >= 0 ? "+" : ""}${fmt(pri, 1)}</span>`;
    }
    chipsHtml += `<span class="chip chip-total">${escapeHtml(t("lbl_total_offset"))}: ${tot >= 0 ? "+" : ""}${fmt(tot, 1)} K</span>`;
    const systemsCount = Math.max(1, Math.min(4, Number(prof.climate_systems || 1)));
    for (let z = 2; z <= systemsCount; z++) {
      const zOff = comb[`offset_s${z}`];
      if (zOff !== null && zOff !== undefined) {
        chipsHtml += `<span class="chip chip-total">S${z}: ${zOff >= 0 ? "+" : ""}${fmt(zOff, 1)} K</span>`;
      }
    }
    chipsHtml += `<span class="chip" style="border-color: #ff9f0a; color: #ff9f0a;">${escapeHtml(t("lbl_hw_chip"))}: ${escapeHtml(
      hwModeName(hw.demand_mode || "normal")
    )}</span>`;
    if (comb.away_mode_active) {
      chipsHtml += `<span class="chip" style="border-color: var(--amber); color: var(--amber);">🧳 ${escapeHtml(t("qm_away_title"))}</span>`;
    }
    if (comb.heater_guard_active) {
      chipsHtml += `<span class="chip chip-guard">🛡 ${escapeHtml(t("lbl_heater_guard"))}</span>`;
    }
    document.getElementById("offsetFormulaBar").innerHTML = chipsHtml;

    const titleEl = document.getElementById("activePageTitle");
    if (titleEl) {
      titleEl.textContent = t(`tab_${state.activeTab}`);
    }

    NP.renderSchematic();
    renderKpis();
    renderAutoProfileBanner();
    renderQuickModesUI();
    renderOverviewModuleStripAndDots();
    renderDirectPumpControls();
    renderPumpBackupSummary();

  function renderPumpBackupSummary() {
    const { state, t, escapeHtml } = NP;
    const box = document.getElementById("pumpBackupSummary");
    const restoreBtn = document.getElementById("btnBackupRestore");
    if (!box) return;
    const snap = (state.config && state.config.pump_backup_snapshot) || {};
    const hasSnap = Boolean(snap && snap.captured_at);
    if (restoreBtn) restoreBtn.disabled = !hasSnap;
    if (!hasSnap) {
      box.textContent = t("backup_empty");
      return;
    }
    const parts = [];
    if (snap.heat_curve_s1 !== undefined) parts.push(`${state.lang === "en" ? "Curve" : "Kurva"} ${snap.heat_curve_s1}`);
    if (snap.base_offset_s1 !== undefined) parts.push(`Offset S1 ${snap.base_offset_s1 >= 0 ? "+" : ""}${snap.base_offset_s1}`);
    if (snap.hotwater_demand_mode) parts.push(`VV: ${snap.hotwater_demand_mode}`);
    if (snap.hotwater_period !== undefined) parts.push(`${state.lang === "en" ? "HW period" : "Period"}: ${snap.hotwater_period}`);
    if (snap.allow_heating !== undefined) parts.push(`${state.lang === "en" ? "Heating" : "Värme"}: ${snap.allow_heating}`);
    const dtStr = new Date(snap.captured_at).toLocaleString(NP.state.lang === "en" ? "en-GB" : "sv-SE", { hour12: false });
    box.innerHTML = `<strong>💾 ${escapeHtml(state.lang === "en" ? "Saved" : "Sparad")} ${escapeHtml(dtStr)}:</strong> ${escapeHtml(parts.join(" · "))}`;
  }

  function renderAdvisorTab() {
    const { state, fmt, escapeHtml } = NP;
    const adv = state.advisor;
    const kpiEl = document.getElementById("advisorKpiGrid");
    if (!adv || !kpiEl) return;
    const isEn = state.lang === "en";
    const en = adv.energy || {};
    const ts = adv.temp_scale || {};

    // 1. 4 Summary KPIs
    const scoreColor = adv.health_score >= 85 ? "var(--green)" : adv.health_score >= 65 ? "var(--amber)" : "var(--red)";
    const ecLabel = adv.energy_class && adv.energy_class !== "unknown"
      ? `${isEn ? "Class" : "Klass"} ${adv.energy_class} (${adv.ref_kwh_m2_min}–${adv.ref_kwh_m2_max} kWh/m²)`
      : `${adv.ref_kwh_m2_min}–${adv.ref_kwh_m2_max} kWh/m²`;

    const pDiffPct =
      en.price_vs_avg_pct !== undefined && en.price_vs_avg_pct !== null
        ? Number(en.price_vs_avg_pct)
        : en.saved_pct > 0
        ? -Number(en.saved_pct)
        : 0;
    const pDiffCol = pDiffPct < -0.5 ? "var(--green)" : pDiffPct > 0.5 ? "var(--amber)" : "var(--text-main)";
    const pDiffTxt = pDiffPct > 0.5 ? `+${fmt(pDiffPct, 1)}%` : pDiffPct < -0.5 ? `${fmt(pDiffPct, 1)}%` : "0%";
    const hasPriceCmp = en.avg_day_price > 0 && (Math.abs(pDiffPct) >= 0.5 || en.avg_run_price !== en.avg_day_price);

    kpiEl.innerHTML = [
      {
        label: isEn ? "System Health" : "Anläggningshälsa",
        val: `<span style="color:${scoreColor}">${adv.health_score} / 100</span>`,
        sub: isEn
          ? `Curve guide ${adv.recommended_curve_min}–${adv.recommended_curve_max} • GP1 idle ${adv.recommended_gp1_standby_min}–${adv.recommended_gp1_standby_max}%`
          : `Riktkurva ${adv.recommended_curve_min}–${adv.recommended_curve_max} • GP1 vila ${adv.recommended_gp1_standby_min}–${adv.recommended_gp1_standby_max}%`,
      },
      {
        label:
          en.energy_source === "measured"
            ? (isEn ? "Est. Monthly (24h Meter)" : "Uppskattad månad (24h mätning)")
            : en.energy_source === "extrapolated"
            ? (isEn ? "Est. Monthly (Scaled)" : "Uppskattad månad (skalad)")
            : (isEn ? "Estimated Operating Cost" : "Uppskattad driftkostnad"),
        val: `~${fmt(en.cost_month_sek, 0)} kr/mån`,
        sub:
          en.energy_source === "measured"
            ? isEn
              ? `${fmt(en.kwh_24h, 1)} kWh/day (${fmt(en.measured_hours, 0)}h meter) • ${ecLabel}`
              : `${fmt(en.kwh_24h, 1)} kWh/dygn (${fmt(en.measured_hours, 0)} h mätning) • ${ecLabel}`
            : en.energy_source === "extrapolated"
            ? isEn
              ? `From ${fmt(en.measured_hours, 1)}h meter (${fmt(en.kwh_24h, 1)} kWh/day) • ${ecLabel}`
              : `Skalad från ${fmt(en.measured_hours, 1)} h elmätare (${fmt(en.kwh_24h, 1)} kWh/dygn) • ${ecLabel}`
            : isEn
            ? `24h rough projection • ${fmt(en.kwh_per_m2_yr, 0)} kWh/m²/yr • ${ecLabel}`
            : `Grov 24h-projektion • ${fmt(en.kwh_per_m2_yr, 0)} kWh/m²/år • ${ecLabel}`,
      },
      {
        label: isEn ? "Pump Price vs Period Avg" : "Pumpens pris vs snitt",
        val: `<span style="color:${pDiffCol}">${pDiffTxt}</span>`,
        sub: hasPriceCmp
          ? isEn
            ? `Run ${fmt(en.avg_run_price, 2)} vs avg ${fmt(en.avg_day_price, 2)} SEK/kWh${en.saved_sek_month > 0 ? ` (~${fmt(en.saved_sek_month, 0)} SEK/mo price diff)` : ""}`
            : `Drift ${fmt(en.avg_run_price, 2)} vs snitt ${fmt(en.avg_day_price, 2)} kr/kWh${en.saved_sek_month > 0 ? ` (~${fmt(en.saved_sek_month, 0)} kr/mån prisskillnad)` : ""}`
          : isEn
          ? "Collecting price & runtime history..."
          : "Samlar in pris- & drifthistorik...",
      },
      {
        label: isEn ? "Rough Saving Potential" : "Möjlig sparpotential (grov)",
        val: en.extra_potential_kr_yr > 0 ? `${isEn ? "up to " : "upp till "}~${fmt(en.extra_potential_kr_yr, 0)} kr/år` : (isEn ? "Optimized!" : "Optimerad!"),
        sub: isEn ? "Rule-of-thumb from cards below — effects may overlap" : "Schablon från rådkorten — effekter kan överlappa",
      },
    ]
      .map(
        (k) => `<div class="kpi-box"><div class="kpi-label">${escapeHtml(k.label)}</div><div class="kpi-value">${k.val}</div><div class="kpi-sub">${escapeHtml(k.sub)}</div></div>`
      )
      .join("");

    // 2. Advisor Cards
    const chip = document.getElementById("advisorHealthChip");
    if (chip) chip.textContent = `${adv.health_score} / 100`;
    const sub = document.getElementById("advisorCurveGuideSub");
    if (sub) {
      sub.textContent = isEn
        ? `Rule of thumb: curve ${adv.recommended_curve_min}–${adv.recommended_curve_max} • GP1 standby ${adv.recommended_gp1_standby_min}–${adv.recommended_gp1_standby_max}%`
        : `Tumregel: kurva ${adv.recommended_curve_min}–${adv.recommended_curve_max} • GP1 viloläge ${adv.recommended_gp1_standby_min}–${adv.recommended_gp1_standby_max}%`;
    }
    const listEl = document.getElementById("advisorCardsList");
    if (listEl) {
      listEl.innerHTML = (adv.cards || [])
        .map((c) => {
          const cls = c.level === "ok" ? "is-ok" : c.level === "warn" ? "is-warn" : "";
          const icon = c.level === "ok" ? "✅" : c.level === "warn" ? "⚠️" : "💡";
          const title = isEn ? c.title_en : c.title_sv;
          const body = isEn ? c.body_en : c.body_sv;
          const pill = c.saving_kr_yr > 0 ? `<span class="advisor-saving-pill">~${fmt(c.saving_kr_yr, 0)} kr/år</span>` : "";
          return `<div class="advisor-card ${cls}"><div><div class="advisor-card-title">${icon} ${escapeHtml(title)}</div><div class="advisor-card-body">${escapeHtml(body)}</div></div>${pill}</div>`;
        })
        .join("");
    }

    // 3. Interactive Temperature Cost Scale
    const scaleSub = document.getElementById("tempScaleSubtitle");
    if (scaleSub) {
      scaleSub.textContent = isEn
        ? `Every +1 °C indoor changes heating cost by ~${fmt(ts.pct_per_degree, 1)}% (baseline ${fmt(ts.current_target_c, 1)} °C = ${fmt(ts.base_month_sek, 0)} SEK/mo)`
        : `Varje 1 °C ändring inne motsvarar ca ${fmt(ts.pct_per_degree, 1)} % i uppvärmningskostnad (baslinje ${fmt(ts.current_target_c, 1)} °C = ${fmt(ts.base_month_sek, 0)} kr/mån)`;
    }

    const slider = document.getElementById("advisorTempSlider");
    const updateTempSim = () => {
      if (!slider) return;
      const val = Number(slider.value);
      const badge = document.getElementById("tempSimValBadge");
      const out = document.getElementById("tempSimReadout");
      const pctBar = Math.max(0, Math.min(100, ((val - 18) / 6) * 100));
      slider.style.setProperty("--pct", `${pctBar.toFixed(1)}%`);
      if (badge) badge.textContent = `${val.toFixed(1)} °C`;
      const diffC = val - Number(ts.current_target_c || 21);
      const dPct = diffC * Number(ts.pct_per_degree || 5);
      const mKwh = Math.round(Number(ts.base_month_kwh || 0) * (1 + dPct / 100));
      const mSek = Math.round(Number(ts.base_month_sek || 0) * (1 + dPct / 100));
      const dMonth = mSek - Math.round(Number(ts.base_month_sek || 0));
      const dYear = Math.round(Number(ts.base_year_sek || 0) * (dPct / 100));
      const sign = dMonth > 0 ? "+" : "";
      const col = dMonth < 0 ? "var(--green)" : dMonth > 0 ? "var(--amber)" : "var(--text-main)";
      if (out) {
        out.innerHTML = isEn
          ? `At <strong>${val.toFixed(1)} °C</strong>: ~${mKwh} kWh/mo (${mSek} SEK/mo) → <span style="color:${col}">${sign}${dMonth} SEK/mo (${sign}${dYear} SEK/yr)</span>`
          : `Vid <strong>${val.toFixed(1)} °C</strong>: ca ${mKwh} kWh/mån (${mSek} kr/mån) → <span style="color:${col}">${sign}${dMonth} kr/mån (${sign}${dYear} kr/år)</span>`;
      }
    };
    if (slider) {
      if (!slider.dataset.bound) {
        slider.value = String(Number(ts.current_target_c || 21).toFixed(1));
        slider.addEventListener("input", updateTempSim);
        slider.dataset.bound = "1";
      }
      updateTempSim();
    }

    const tblWrap = document.getElementById("tempScaleTableWrap");
    if (tblWrap) {
      const rowsHtml = (ts.rows || [])
        .map((r) => {
          const sign = r.diff_month_sek > 0 ? "+" : "";
          const col = r.diff_month_sek < 0 ? "var(--green)" : r.diff_month_sek > 0 ? "var(--amber)" : "var(--text-muted)";
          return `<tr class="${r.is_current ? "is-current-row" : ""}">
            <td>${r.temp_c.toFixed(1)} °C ${r.is_current ? (isEn ? "(Current)" : "(Ditt mål)") : ""}</td>
            <td>${r.delta_pct > 0 ? "+" : ""}${r.delta_pct.toFixed(1)}%</td>
            <td>${fmt(r.month_kwh, 0)} kWh</td>
            <td>${fmt(r.month_sek, 0)} kr</td>
            <td style="color:${col};font-weight:700;">${r.is_current ? "—" : `${sign}${fmt(r.diff_month_sek, 0)} kr/mån (${sign}${fmt(r.diff_year_sek, 0)} kr/år)`}</td>
          </tr>`;
        })
        .join("");
      tblWrap.innerHTML = `<table class="temp-scale-table">
        <thead><tr>
          <th>${isEn ? "Indoor Temp" : "Innetemp"}</th>
          <th>${isEn ? "Change" : "Förändring"}</th>
          <th>${isEn ? "Est. kWh/mo" : "Ca kWh/mån"}</th>
          <th>${isEn ? "Est. Cost/mo" : "Ca kostnad/mån"}</th>
          <th>${isEn ? "Difference vs Current" : "Skillnad mot idag"}</th>
        </tr></thead>
        <tbody>${rowsHtml}</tbody>
      </table>`;
    }
  }

    renderModuleBadgesAndHwView();
    renderDiagnostics();
    renderAdvisorTab();
    redrawVisibleCharts();
  };

  document.addEventListener("DOMContentLoaded", init);
})();
