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
    if (boot.config_defaults) state.configDefaults = boot.config_defaults;
    if (boot.app_version) state.appVersion = boot.app_version;
    if (boot.pump_models) state.pumpModels = boot.pump_models;
    if (boot.connection_profiles) state.connectionProfiles = boot.connection_profiles;
    if (boot.entity_specs) state.entitySpecs = boot.entity_specs;
    state.haInfo = boot.ha_info || {};
    state.telemetry = boot.telemetry || {};
    state.evaluation = boot.evaluation || {};
    state.advisor = boot.advisor || null;
    state.stats24h = boot.stats_24h || {};
    state.periodStats = boot.period_stats || null;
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
    const reqHours = Number(state.historyHours || 24);
    try {
      const snap = await api(`state?hours=${reqHours}`, "GET");
      if (snap.config && snap.config.pump_settings && state.config) {
        state.config.pump_settings = snap.config.pump_settings;
        if (!state.hasUnsavedFormEdits) {
          state.config = snap.config;
          state.savedConfigSnapshot = deepClone(snap.config);
        }
      }
      state.telemetry = snap.telemetry || state.telemetry;
      if (snap.app_version) state.appVersion = snap.app_version;
      state.evaluation = snap.evaluation || state.evaluation;
      if (snap.advisor) state.advisor = snap.advisor;
      state.stats24h = snap.stats_24h || state.stats24h;
      if (Number(state.historyHours || 24) === reqHours) {
        if (snap.period_stats) state.periodStats = snap.period_stats;
        state.history = snap.history || state.history;
      }
      if (Array.isArray(snap.config_warnings)) state.configWarnings = snap.config_warnings;
      if (snap.write_safety) state.writeSafety = snap.write_safety;
      if (snap.mapping_profile) state.mappingProfile = snap.mapping_profile;
      state.logs = snap.logs || state.logs;
      NP.renderLiveViews();
      // Del J: reflect external HA away_mode change in the form without losing unsaved edits.
      if (typeof NP.isAwayModeActive === "function") {
        const awayEl = document.querySelector('#formQuickModes [data-adv-id="away_plan"]');
        const awayNow = NP.isAwayModeActive();
        const wasAway = state._prevAwayOn === true;
        if (!state.hasUnsavedFormEdits && typeof NP.renderFormsFromConfig === "function") {
          if (awayEl && ((awayNow && !awayEl.open) || (wasAway && !awayNow))) {
            NP.renderFormsFromConfig();
          } else if (state._prevAwayOn === undefined) {
            state._prevAwayOn = awayNow;
          }
        } else if (state.hasUnsavedFormEdits && awayEl) {
          if (wasAway && !awayNow && (!NP.hasUnsavedAwayBoxEdits || !NP.hasUnsavedAwayBoxEdits())) {
            if (state.openAdvSections) state.openAdvSections.away_plan = false;
            awayEl.open = false;
            state._prevAwayOn = false;
          } else if (!wasAway && awayNow) {
            awayEl.open = true;
            state._prevAwayOn = true;
          } else if (wasAway && !awayNow) {
            state._prevAwayOn = false;
          }
        }
      }
    } catch (e) {
      console.warn("Snapshot poll warning:", e);
    }
  }

  async function fetchDailyHistory(days) {
    const { state, api } = NP;
    const reqDays = Number(days);
    try {
      const res = await api(`history/daily?days=${reqDays}`);
      if (Number(state.dailyHistoryDays) !== reqDays) return;
      if (res && Array.isArray(res.days)) {
        state.dailyHistory = res;
        NP.renderDailyHistorySection();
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
    const reqHours = Number(state.historyHours || 24);
    const reqDays = Number(state.dailyHistoryDays || 90);
    try {
      const [res, entResp, hist, daily] = await Promise.all([
        api("evaluate", "POST"),
        api("entities"),
        api(`history?hours=${reqHours}`),
        api(`history/daily?days=${reqDays}`),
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
      if (Number(state.historyHours || 24) === reqHours) {
        state.history = hist.history || state.history;
        if (hist.period_stats) state.periodStats = hist.period_stats;
      }
      if (Number(state.dailyHistoryDays || 90) === reqDays && daily && Array.isArray(daily.days)) {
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
    "other_heat_power_sensor",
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

    const priceStripEl = document.getElementById("priceLiveStrip");
    if (priceStripEl) {
      priceStripEl.addEventListener("click", (ev) => {
        const btn = ev.target.closest("[data-jump-safety]");
        if (!btn) return;
        activateTab("curve");
        requestAnimationFrame(() => {
          const target = document.getElementById("formSafety");
          const card = target ? target.closest(".card") : null;
          if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
        });
      });
    }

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
          if (Number(state.historyHours) !== hrs) return;
          state.history = hist.history || state.history;
          if (hist.period_stats) state.periodStats = hist.period_stats;
          NP.renderLiveViews();
          NP.drawHistoryChart();
          if (NP.drawIndoorChart) NP.drawIndoorChart();
        } catch (e) {
          console.warn("History fetch warning:", e);
        }
      });
    });

    document.querySelectorAll("#logFilterSegmented .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.logFilter = btn.dataset.lfilter;
        document.querySelectorAll("#logFilterSegmented .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        NP.renderDiagnostics();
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
      NP.renderDirectPumpControls(); // v1.9.18: pump tiles lock/unlock with the mode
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
      const resetBtn = ev.target.closest("[data-reset-field]");
      if (resetBtn) {
        ev.preventDefault();
        const path = resetBtn.dataset.resetField;
        const defVal = NP.getDefaultForPath ? NP.getDefaultForPath(path) : undefined;
        if (defVal === undefined || !state.config) return;
        NP.syncDraftToStateConfig();
        setDeep(state.config, path, defVal);
        const numEl = document.querySelector(`[data-cfg-num="${path}"]`);
        if (numEl) {
          numEl.value = String(defVal);
          if (numEl.type === "range" && numEl.classList.contains("apple-range")) {
            const minV = Number(numEl.min);
            const maxV = Number(numEl.max);
            const val = Number(numEl.value);
            const pct = Math.max(0, Math.min(100, ((val - minV) / Math.max(1e-6, maxV - minV)) * 100));
            numEl.style.setProperty("--pct", `${pct.toFixed(1)}%`);
            const wrap = numEl.closest(".slider-field");
            const badge = wrap && wrap.querySelector(".slider-val-badge");
            if (badge) {
              const digits = Number(numEl.dataset.digits || 0);
              const sign = numEl.dataset.plus === "1" && val > 0 ? "+" : "";
              const unit = numEl.dataset.unit || "";
              badge.textContent = `${sign}${val.toFixed(digits)}${unit}`;
            }
          }
          if (NP.refreshFieldDefaultRow) NP.refreshFieldDefaultRow(numEl);
          if (path === "safety.min_total_offset" || path === "safety.max_total_offset") {
            if (NP.refreshTotalOffsetRange) NP.refreshTotalOffsetRange();
          }
        } else {
          NP.renderFormsFromConfig();
          NP.renderAll();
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
      "indoor.enabled": ["indoor.draft_guard_enabled"],
      "weather.enabled": ["weather.wind_enabled", "weather.sun_enabled"],
      "price.enabled": ["price.include_vat", "price.min_indoor_guard_enabled"],
      "hotwater.enabled": [
        "hotwater.vv_ai_learning_enabled",
        "hotwater.vv_ai_use_price",
        "hotwater.auto_luxury_enabled",
      ],
      "fan.enabled": ["fan.co2_enabled", "fan.humidity_enabled", "fan.low_cpr_enabled"],
    };

    document.addEventListener("input", (ev) => {
      const el = ev.target;
      if (!el || !el.dataset) return;
      if (el.dataset.cfgNum || el.dataset.cfgStr) {
        markDirty(true);
        if (NP.refreshFieldDefaultRow) NP.refreshFieldDefaultRow(el);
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
        if (el.dataset.cfgNum === "safety.min_total_offset" || el.dataset.cfgNum === "safety.max_total_offset") {
          if (NP.refreshTotalOffsetRange) NP.refreshTotalOffsetRange();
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
              "hotwater.vv_ai_cycle_weeks",
              "price.source",
              "price.pricing_mode",
              "weather.source",
            ].includes(el.dataset.cfgStr)
          ) {
            NP.renderFormsFromConfig();
            NP.renderAll();
          } else if (el.dataset.cfgStr.startsWith("entities.")) {
            NP.renderEntitiesListOnly();
          } else if (NP.refreshFieldDefaultRow) {
            NP.refreshFieldDefaultRow(el);
          }
        }
      } else if (el.dataset.cfgNum && NP.refreshFieldDefaultRow) {
        NP.refreshFieldDefaultRow(el);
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
        if (state.hasUnsavedFormEdits) {
          if (typeof NP.syncDraftToStateConfig === "function") {
            NP.syncDraftToStateConfig();
          }
          state.config.quick_modes = state.config.quick_modes || {};
          state.config.quick_modes[key] =
            res.config.quick_modes && Object.prototype.hasOwnProperty.call(res.config.quick_modes, key)
              ? res.config.quick_modes[key]
              : nextVal;
        } else {
          state.config.quick_modes = res.config.quick_modes;
        }
        if (state.savedConfigSnapshot) {
          state.savedConfigSnapshot.quick_modes = NP.deepClone(res.config.quick_modes);
        }
      }
      state.telemetry = res.telemetry || state.telemetry;
      state.evaluation = res.evaluation || state.evaluation;
      state.stats24h = res.stats_24h || state.stats24h;
      state.logs = res.logs || state.logs;
      if (typeof NP.renderFormsFromConfig === "function") NP.renderFormsFromConfig();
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
    // v1.9.22 / v1.9.57: separate Auto (green), Manual (amber) and Add. heat only (red).
    const pumpOpMode = state.telemetry ? state.telemetry.pump_operating_mode : null;
    const opRec = NP.getRecommendation("pump_operating_mode", pumpOpMode, state.lang);
    const opIsAuto = pumpOpMode === "auto";
    const opIsManual = pumpOpMode === "manual";
    const opIsAddHeat = pumpOpMode === "add_heat_only";
    const opTitle = opIsAuto
      ? t("op_mode_title_auto")
      : opIsManual
        ? t("op_mode_title_manual")
        : opIsAddHeat
          ? t("op_mode_title_addheat")
          : t("op_mode_title");
    const opSub = opIsAuto
      ? opRec.badge
      : (opIsManual || opIsAddHeat)
        ? `${opRec.badge} · ${opRec.sub}`
        : t("op_mode_sub_unknown");
    const opPill = opIsAuto ? "✓" : (opIsManual || opIsAddHeat) ? "!" : "?";
    const liveOff = state.telemetry ? state.telemetry.current_offset_s1 : null;
    const offTxt = liveOff !== null && liveOff !== undefined && Number.isFinite(Number(liveOff))
      ? `${t("op_mode_offset")}: ${Number(liveOff) > 0 ? "+" : ""}${fmt(liveOff, Number.isInteger(Number(liveOff)) ? 0 : 1)}\u00a0K`
      : "";
    const opCls = opIsAuto ? "is-op-auto" : opIsAddHeat ? "is-op-addheat" : opIsManual ? "is-op-manual" : "";
    const awayOn = typeof NP.isAwayModeActive === "function"
      ? NP.isAwayModeActive()
      : (awayEval.phase
          ? Boolean(awayEval.active)
          : (Boolean(qm.away_mode_enabled) || Boolean(state.telemetry && state.telemetry.away_mode)));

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
          ${offTxt ? `<div class="quick-mode-sub quick-mode-sub-strong">${escapeHtml(offTxt)}</div>` : ""}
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
    const safetyBadgeEl = document.getElementById("badgeSafetyLive");
    if (safetyBadgeEl) {
      safetyBadgeEl.classList.toggle("is-active", guardOn);
      safetyBadgeEl.textContent = guardOn ? (guardTriggered ? t("lbl_heater_guard") : t("badge_active")) : t("badge_heater_guard_off");
    }

    const hw = ev.hotwater || {};
    const hwCtrl = NP.isHwControllable();
    if (!hwCtrl) {
      setBadge("badgeHwLive", false, "");
      const hwBadge = document.getElementById("badgeHwLive");
      if (hwBadge) hwBadge.textContent = t("hw_controlled_by_pump");
    } else {
      setBadge("badgeHwLive", c.hotwater && c.hotwater.enabled, `${t("badge_active")} • ${hwModeName(hw.demand_mode || "normal")}`);
    }

    const fan = ev.fan || {};
    setBadge("badgeFanLive", c.fan && c.fan.enabled, `${t("badge_active")} • ${fan.target_speed || "normal"}`);

    const renderStrip = (id, tiles) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.innerHTML = tiles
        .map((item) => {
          const tag = item.jumpSafety ? 'button type="button" class="live-mini-box is-clickable" data-jump-safety="1"' : 'div class="live-mini-box"';
          const closeTag = item.jumpSafety ? "button" : "div";
          return `
          <${tag}>
            <div class="live-mini-label">${escapeHtml(item.label)}</div>
            <div class="live-mini-val ${escapeHtml(item.cls || "")}">${escapeHtml(item.val)}</div>
            ${item.sub ? `<div class="live-mini-sub">${escapeHtml(item.sub)}</div>` : ""}
          </${closeTag}>`;
        })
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
    const draftCfgOn = Boolean(c.indoor && c.indoor.enabled && c.indoor.draft_guard_enabled);
    const draftActive = Boolean(indRes.draft_guard_active);
    const indOffDisp = NP.getOffsetDisplay(indOff, "neutral", state.lang, { digits: 2 });
    const indoorStripItems = [
      { label: state.lang === "en" ? "Indoor Temp S1" : "Inomhustemperatur", val: fmt(tel.indoor_temp_s1, 2, " °C"), sub: `${t("lbl_target_short")}: ${fmt(indRes.target_s1 ?? (c.indoor && c.indoor.target_s1), 1, " °C")}` },
      { label: state.lang === "en" ? "Deviation" : "Avvikelse", val: devPct !== null && devPct !== undefined ? `${devPct >= 0 ? "+" : ""}${fmt(devPct, 1)} %` : "—", cls: devPct !== null && Math.abs(devPct) > 2 ? "amber" : "" },
      { label: state.lang === "en" ? "Curve Offset" : "Kurvjustering", val: indOffDisp.text, sub: indOffDisp.sub, cls: indOffDisp.cls },
      { label: t("kpi_outdoor"), val: fmt(tel.outdoor_temp, 1, " °C") },
      { label: t("kpi_degree_min"), val: dmDisplayVal, sub: dmUnmeasuredSub, cls: dmUnmeasured ? "amber" : "" },
    ];
    if (draftCfgOn || draftActive) {
      const frozenTxt = indRes.draft_guard_frozen_s1 !== null && indRes.draft_guard_frozen_s1 !== undefined
        ? `${t("draft_guard_holding_prefix")} ${fmt(indRes.draft_guard_frozen_s1, 1, " °C")}`
        : "";
      const remTxt = indRes.draft_guard_remaining_min !== null && indRes.draft_guard_remaining_min !== undefined
        ? `${indRes.draft_guard_remaining_min} ${t("draft_guard_min_left")}`
        : "";
      const activeSub = [frozenTxt, remTxt].filter(Boolean).join(" · ");
      const armedSub = `≥ ${fmt((c.indoor && c.indoor.draft_drop_c) ?? 0.6, 1, " °C")} / 30 min · ${Math.round((c.indoor && c.indoor.draft_hold_min) ?? 45)} min`;
      indoorStripItems.push({
        label: t("draft_guard_tile_lbl"),
        val: draftActive ? t("draft_guard_active_val") : t("draft_guard_ready_val"),
        sub: draftActive ? activeSub : armedSub,
        cls: draftActive ? "amber" : "green",
      });
    }
    renderStrip("indoorLiveStrip", indoorStripItems);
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
    const guardCfgOn = Boolean(c.safety && c.safety.heater_guard_enabled);
    const hgInfo = combRes.heater_guard || null;
    const guardIsActive = Boolean(combRes.heater_guard_active);
    const guardIsResting = Boolean(hgInfo && hgInfo.resting);
    const dmStartVal = Number((hgInfo && hgInfo.start_dm !== null && hgInfo.start_dm !== undefined) ? hgInfo.start_dm : ((c.safety && c.safety.heater_start_dm) ?? -400));
    const dmMarginVal = Number((c.safety && c.safety.heater_margin_dm) ?? 90);
    const dmFloorVal = Math.round((hgInfo && hgInfo.floor_dm !== null && hgInfo.floor_dm !== undefined) ? Number(hgInfo.floor_dm) : (dmStartVal + dmMarginVal));
    const indoorDropCfg = Number((c.safety && c.safety.heater_guard_indoor_drop_c) ?? 1.0);
    const guardRec = NP.getRecommendation("heater_guard_enabled", guardCfgOn, state.lang);
    const guardStateTxt = !guardCfgOn
      ? guardRec.badge
      : guardIsActive
      ? t("heater_guard_state_active")
      : guardIsResting
      ? t("heater_guard_state_resting")
      : t("heater_guard_state_ready");
    const guardStateCls = guardRec.cls;
    const guardSubTxt = guardCfgOn
      ? (guardIsResting && hgInfo && (state.lang === "en" ? hgInfo.summary_en : hgInfo.summary_sv)
          ? `${state.lang === "en" ? hgInfo.summary_en : hgInfo.summary_sv} · ${guardRec.sub}`
          : `${guardRec.sub} · ${state.lang === "en" ? "DM floor" : "GM-gräns"} ${dmFloorVal} · ${state.lang === "en" ? "Drop" : "Sänkning"} ${fmt(indoorDropCfg, 1)} °C`)
      : t("heater_guard_open_sub");
    const curOffS1 =
      tel.current_offset_s1 !== null && tel.current_offset_s1 !== undefined && Number.isFinite(Number(tel.current_offset_s1))
        ? Number(tel.current_offset_s1)
        : null;
    const curOffS1Val = curOffS1 !== null ? `${curOffS1 >= 0 ? "+" : ""}${fmt(curOffS1, 1)} K` : "\u2013";
    const auxRunning = Number(tel.heater_power || 0) > 0.1;
    renderStrip("safetyLiveStrip", [
      { label: t("lbl_total_offset"), val: curOffS1Val },
      { label: t("kpi_degree_min"), val: dmDisplayVal, sub: dmUnmeasuredSub, cls: dmUnmeasured ? "amber" : "" },
      { label: state.lang === "en" ? "Aux Heater" : "Elpatron just nu", val: fmt(tel.heater_power, 1, " kW"), cls: auxRunning ? "amber" : "" },
      { label: t("lbl_heater_guard_tile"), val: guardStateTxt, sub: guardSubTxt, cls: guardStateCls },
    ]);

    const wRes = ev.weather || {};
    const weaOffDisp = NP.getOffsetDisplay(weaOff, "neutral", state.lang, { digits: 2 });
    renderStrip("weatherLiveStrip", [
      { label: state.lang === "en" ? "Outdoor Now" : "Ute just nu", val: fmt(tel.outdoor_temp, 1, " °C") },
      { label: `${t("lbl_forecast_short")} (+${(c.weather && c.weather.lookahead_hours) || 6}h)`, val: fmt(wRes.forecast_temp, 1, " °C") },
      { label: state.lang === "en" ? "Wind" : "Vindstyrka", val: fmt(wRes.forecast_wind, 1, " m/s") },
      { label: state.lang === "en" ? "Solar" : "Solinstrålning", val: fmt(wRes.forecast_solar_wm2, 0, " W/m²") },
      { label: t("lbl_weather_part"), val: weaOffDisp.text, sub: weaOffDisp.sub, cls: weaOffDisp.cls },
      {
        label: state.lang === "en" ? "Weather source" : "Väderkälla",
        val: ({
          ha_entity: state.lang === "en" ? "HA weather" : "HA-väder",
          open_meteo: "Open-Meteo",
          demo: state.lang === "en" ? "Demo" : "Demo",
          none: state.lang === "en" ? "No forecast" : "Ingen prognos",
        })[wRes.source] || "—",
        sub: wRes.source_detail || "",
      },
    ]);

    const pRes = ev.price || {};
    const priceOn = Boolean(c.price && c.price.enabled);
    const hasCurPrice = priceOn && pRes.current_price !== null && pRes.current_price !== undefined && Number.isFinite(Number(pRes.current_price));
    const formatPriceLevel = (lvl) => {
      if (!hasCurPrice) return "\u2013";
      const code = String(lvl || "NORMAL").toUpperCase();
      const isEn = state.lang === "en";
      if (code === "VERY_CHEAP") return isEn ? "Very cheap" : "Mycket billigt";
      if (code === "CHEAP") return isEn ? "Cheap" : "Billigt";
      if (code === "EXPENSIVE") return isEn ? "Expensive" : "Dyrt";
      if (code === "VERY_EXPENSIVE") return isEn ? "Very expensive" : "Mycket dyrt";
      if (code === "NORMAL") return isEn ? "Normal" : "Normalt";
      return code.replace(/_/g, " ");
    };
    const priOffDisp = NP.getOffsetDisplay(priOff, "price", state.lang, { digits: 2, enabled: priceOn });
    renderStrip("priceLiveStrip", [
      {
        label: t("kpi_price_now"),
        val: hasCurPrice ? `${fmt(pRes.current_price, 2)} kr/kWh` : "\u2013",
        cls: NP.getPriceTone(pRes.heat_level, hasCurPrice),
      },
      {
        label: state.lang === "en" ? "Heat Price Level" : "Elprisnivå Värme",
        val: formatPriceLevel(pRes.heat_level),
        cls: NP.getPriceTone(pRes.heat_level, hasCurPrice),
      },
      {
        label: state.lang === "en" ? "HW Price Level" : "Elprisnivå VV",
        val: formatPriceLevel(pRes.hw_level),
        cls: NP.getPriceTone(pRes.hw_level, hasCurPrice),
      },
      {
        label: state.lang === "en" ? "Spread / Avg" : "Spridning / Snitt",
        val:
          hasCurPrice &&
          pRes.spread !== null &&
          pRes.spread !== undefined &&
          pRes.avg_price !== null &&
          pRes.avg_price !== undefined
            ? `${fmt(pRes.spread, 2)} / ${fmt(pRes.avg_price, 2)}`
            : "\u2013",
      },
      {
        label: t("lbl_price_offset_k"),
        val: priOffDisp.text,
        sub: priOffDisp.sub,
        cls: priOffDisp.cls,
      },
      {
        label: t("lbl_heater_guard_tile"),
        val: guardStateTxt,
        sub: guardCfgOn ? guardRec.sub : t("heater_guard_open_sub"),
        cls: guardStateCls,
        jumpSafety: true,
      },
    ]);
    {
      const strip = document.getElementById("priceLiveStrip");
      let note = document.getElementById("priceSourceNote");
      const srcLabel = ({
        tibber_api: "Tibber",
        ha_sensor: state.lang === "en" ? "HA sensor" : "HA-sensor",
        spot_api: state.lang === "en" ? "elprisetjustnu.se · Spot price" : "elprisetjustnu.se · Spotpris",
        demo: state.lang === "en" ? "Demo prices" : "Demopriser",
        none: state.lang === "en" ? "No prices" : "Inga priser",
      })[pRes.source] || "";
      const srcPrefix = srcLabel
        ? `${state.lang === "en" ? "Price source" : "Priskälla"}: ${srcLabel}`
        : "";
      const extraNote = (state.lang === "en" ? pRes.source_note_en : pRes.source_note_sv) || "";
      const noteText = [srcPrefix, extraNote].filter(Boolean).join(" · ");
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

    const fanSpeedMap = {
      low: state.lang === "en" ? "Low" : "Låg",
      normal: "Normal",
      high: state.lang === "en" ? "High" : "Hög",
      boost: state.lang === "en" ? "Boost" : "Forcering",
    };
    const fanSpeedRaw = String(fan.target_speed || "normal").toLowerCase();
    const fanSpeedLbl = fanSpeedMap[fanSpeedRaw] || (fan.target_speed || "Normal");
    renderStrip("fanLiveStrip", [
      { label: "CO₂", val: fmt(tel.co2_ppm, 0, " ppm") },
      { label: state.lang === "en" ? "Humidity" : "Luftfuktighet", val: fmt(tel.humidity_rh, 0, " %") },
      { label: t("kpi_outdoor"), val: fmt(tel.outdoor_temp, 1, " °C") },
      { label: state.lang === "en" ? "Fan Mode" : "Fläktläge", val: fanSpeedLbl },
    ]);

    // 1. Tank Live Status Card (Top-Right on Hot Water tab)
    const hwPanel = document.getElementById("hwLiveSummaryPanel");
    if (hwPanel) {
      const hwCfg = c.hotwater || {};
      const stObj = ev.status && (state.lang === "en" ? ev.status.en : ev.status.sv);
      const reason = hwCtrl
        ? ((stObj && stObj.hotwater) || (state.lang === "en" ? hw.reason_en : hw.reason_sv))
        : ((stObj && stObj.hotwater) || t("hw_readonly_notice"));
      const hwModeDisplay = hwCtrl ? hwModeName(hw.demand_mode || "normal") : t("hw_controlled_by_pump");
      const hwSubDisplay = hwCtrl
        ? (hw.target_temp_c ? `${escapeHtml(t("hw_target_temp"))}: ${escapeHtml(fmt(hw.target_temp_c, 0, " °C"))}` : (hwCfg.enabled ? escapeHtml(t("hw_active_control")) : escapeHtml(t("badge_off"))))
        : escapeHtml(t("hw_readonly_sub"));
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
            <div class="kpi-value">${escapeHtml(hwModeDisplay)}</div>
            <div class="kpi-sub">${hwSubDisplay}</div>
          </div>
          <div class="kpi-box">
            <div class="kpi-label">${state.lang === "en" ? "24h Hot Water Runtime" : "VV-drifttid senaste 24h"}</div>
            <div class="kpi-value">${escapeHtml(fmt(state.stats24h && state.stats24h.hotwater_hours_24h, 1, " h"))}</div>
            <div class="kpi-sub">${hwCfg.strategy === "vv_ai" ? `${t("hw_strategy_vvai")} (${Number(hwCfg.vv_ai_cycle_weeks) === 2 ? "336 h" : "168 h"})` : t("hw_strategy_price")}</div>
          </div>
        </div>
        ${reason ? `<div class="info-box-section" style="margin-top: 0;">${escapeHtml(reason)}</div>` : ""}
      `;
    }

    // 2. Unified VV-AI 7-Day Human-Readable Schedule + 168h Chart
    // Shown when strategy == "vv_ai" OR background learning is active under "price_levels".
    const vvaiCard = document.getElementById("chartCardVvAi");
    const dayGrid = document.getElementById("vvAiDayCardsGrid");
    const previewPill = document.getElementById("vvAiPreviewPill");
    const hwEnabled = Boolean(c.hotwater && c.hotwater.enabled);
    const isVvAi = !c.hotwater || (c.hotwater.strategy || "vv_ai") === "vv_ai";
    const learnEnabled = Boolean(c.hotwater && c.hotwater.vv_ai_learning_enabled);
    const showVvAiCard = isVvAi || learnEnabled;
    const vvai = ev.vv_ai || {};
    const isEnLang = state.lang === "en";
    const obsH = Number(vvai.observed_hours ?? 0);
    const reqH = Number(vvai.required_observed_hours ?? ((c.hotwater && Number(c.hotwater.vv_ai_cycle_weeks) === 2) ? 336 : 168));
    const warmupComplete = vvai.warmup_complete !== false;
    const cycleWeeks = Number(vvai.cycle_weeks ?? (c.hotwater && c.hotwater.vv_ai_cycle_weeks) ?? 1);
    const isoWk = vvai.active_iso_week || "";
    const parityLabel =
      vvai.active_week_parity === "even"
        ? (isEnLang ? "Even week" : "Jämn vecka")
        : (isEnLang ? "Odd week" : "Udda vecka");

    if (vvaiCard) {
      vvaiCard.style.display = showVvAiCard ? "block" : "none";
      vvaiCard.classList.toggle("vvai-preview-dim", !hwEnabled);
    }
    if (previewPill) {
      let pillText = "";
      if (!hwEnabled) {
        pillText = t("vv_preview_off");
      } else if (!isVvAi && learnEnabled) {
        pillText = isEnLang
          ? `Background learning ${obsH}/${reqH} h · Price levels active`
          : `Bakgrundsinlärning ${obsH}/${reqH} h · Elprisnivåer styr`;
      } else if (!warmupComplete) {
        pillText = isEnLang
          ? `Learning ${obsH}/${reqH} h · Price fallback active`
          : `Inlärning ${obsH}/${reqH} h · Prisstyrd fallback aktiv`;
      } else if (cycleWeeks === 2) {
        pillText = `${parityLabel}${isoWk ? ` · v.${isoWk}` : ""}`;
      }
      previewPill.style.display = pillText ? "inline-block" : "none";
      previewPill.textContent = pillText;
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

    if (showVvAiCard && dayGrid) {
      const wk = vvai.weekly_chart || [];
      const curHow = Number(vvai.current_hour_of_week ?? 0);
      const curDay = Math.floor(curHow / 24);
      const fullDayNames =
        state.lang === "en"
          ? ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
          : ["Måndag", "Tisdag", "Onsdag", "Torsdag", "Fredag", "Lördag", "Söndag"];

      const statusNotes = [];
      if (cycleWeeks === 2) {
        const evenObs = Number(vvai.observed_even_hours ?? 0);
        const oddObs = Number(vvai.observed_odd_hours ?? 0);
        statusNotes.push(
          isEnLang
            ? `Showing ${parityLabel}${isoWk ? ` (W${isoWk})` : ""} · Even: ${evenObs}/168 h · Odd: ${oddObs}/168 h`
            : `Visar ${parityLabel}${isoWk ? ` (v.${isoWk})` : ""} · Jämn: ${evenObs}/168 h · Udda: ${oddObs}/168 h`
        );
      }
      if (!isVvAi && learnEnabled) {
        statusNotes.push(
          isEnLang
            ? `Collecting VV-AI data (${obsH}/${reqH} h) in the background while Electricity Price Levels control hot water.`
            : `Samlar in VV-AI-data (${obsH}/${reqH} h) i bakgrunden medan Elprisnivåer styr varmvattnet.`
        );
      } else if (!warmupComplete) {
        statusNotes.push(
          isEnLang
            ? `Learning in progress (${obsH}/${reqH} h observed) – VV-AI activates after a full cycle; price-level fallback active until then.`
            : `Inlärning pågår (${obsH}/${reqH} h observerade) – VV-AI tar över efter hel cykel; prisstyrd fallback är aktiv tills dess.`
        );
      }
      // v1.9.23: while VV-AI has not learnt any draw yet, one line says
      // so instead of an empty "usual shower" row on every day card.
      const anyPeak = wk.some((s) => Number(s.profile_drop_c || 0) >= 1.5);
      const otherWk = cycleWeeks === 2 && vvai.other_week && Array.isArray(vvai.other_week.profile_drop_c) ? vvai.other_week : null;
      const obsCur = Array.isArray(vvai.observed_168) ? vvai.observed_168 : null;
      let cardsHtml = "";
      if (statusNotes.length) {
        cardsHtml += `<div class="vvai-learning-note" style="grid-column: 1 / -1;">${escapeHtml(statusNotes.join(" · "))}</div>`;
      } else if (!anyPeak) {
        cardsHtml += `<div class="vvai-learning-note" style="grid-column: 1 / -1;">${escapeHtml(t("vv_learning_note"))}</div>`;
      }
      if (otherWk) {
        const curParWord = vvai.active_week_parity === "even" ? (isEnLang ? "even" : "jämn") : (isEnLang ? "odd" : "udda");
        const curHead = isEnLang
          ? `This week (${isoWk ? `W${isoWk}, ` : ""}${curParWord})`
          : `Denna vecka (${isoWk ? `v. ${isoWk}, ` : ""}${curParWord})`;
        cardsHtml += `<div class="vvai-week-heading">${escapeHtml(curHead)}</div>`;
      }
      const renderDayRow = (drops, obsArr, isCurrentWeek) => {
        let rowHtml = "";
        for (let d = 0; d < 7; d++) {
          const sliceDrops = drops.slice(d * 24, (d + 1) * 24);
          const sliceObs = obsArr ? obsArr.slice(d * 24, (d + 1) * 24) : null;
          const allUnobs = sliceObs ? sliceObs.every((ok) => !ok) : false;
          const totalDrop = sliceDrops.reduce((acc, v) => acc + Number(v || 0), 0);
          const pct = Math.min(100, Math.round((totalDrop / 12.0) * 100));

          let levelLbl = allUnobs ? (isEnLang ? "Not learned yet" : "Inte inlärt än") : t("vv_day_none");
          if (!allUnobs) {
            if (totalDrop >= 6.0) levelLbl = t("vv_usage_high");
            else if (totalDrop >= 3.0) levelLbl = t("vv_usage_med");
            else if (totalDrop >= 1.0) levelLbl = t("vv_usage_low");
          }

          const peakHours = sliceDrops
            .map((v, h) => ({ h, v: Number(v || 0) }))
            .filter((x) => x.v >= 1.5)
            .sort((a, b) => b.v - a.v)
            .slice(0, 2)
            .map((x) => x.h)
            .sort((a, b) => a - b)
            .map((h) => `${String(h).padStart(2, "0")}:00`);

          let chargeHtml = "";
          if (isCurrentWeek) {
            const slice = wk.slice(d * 24, (d + 1) * 24);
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
            chargeHtml = `<div class="vvai-charge-tag ${isChargingDay ? "" : "idle"}">${escapeHtml(chargeText)}</div>`;
          }

          const showPeaks = isCurrentWeek ? anyPeak : drops.some((v) => Number(v || 0) >= 1.5);
          rowHtml += `
            <div class="vvai-day-card ${isCurrentWeek && d === curDay ? "is-today" : ""}"${allUnobs ? ' style="opacity:0.65;"' : ""}>
              <div class="vvai-day-head">
                <span>${escapeHtml(fullDayNames[d])}</span>
                ${isCurrentWeek && d === curDay ? `<span style="color: var(--accent); font-size: 11px;">● ${isEnLang ? "Now" : "Nu"}</span>` : ""}
              </div>
              <div class="vvai-usage-bar-track">
                <div class="vvai-usage-bar-fill" style="width: ${pct}%;"></div>
              </div>
              <div class="vvai-day-meta">
                <div>${escapeHtml(levelLbl)}</div>
                ${showPeaks ? `<div style="margin-top: 3px;">${escapeHtml(t("vv_day_peaks"))}: <strong>${
                  peakHours.length ? peakHours.map((h) => `<span class="nowrap">${escapeHtml(h)}</span>`).join(", ") : "—"
                }</strong></div>` : ""}
              </div>
              ${chargeHtml}
            </div>`;
        }
        return rowHtml;
      };

      cardsHtml += renderDayRow(wk.map((s) => Number(s.profile_drop_c || 0)), obsCur, true);
      if (otherWk) {
        const oPar = otherWk.parity === "even" ? (isEnLang ? "even" : "jämn") : (isEnLang ? "odd" : "udda");
        const oParCap = otherWk.parity === "even" ? (isEnLang ? "Even" : "Jämna") : (isEnLang ? "Odd" : "Udda");
        const oHead = otherWk.is_prev_week
          ? (isEnLang ? `Last week (W${otherWk.iso_week}, ${oPar})` : `Förra veckan (v. ${otherWk.iso_week}, ${oPar})`)
          : (isEnLang ? `${oParCap} weeks (most recent W${otherWk.iso_week})` : `${oParCap} veckor (senast v. ${otherWk.iso_week})`);
        cardsHtml += `<div class="vvai-week-heading">${escapeHtml(oHead)}</div>`;
        cardsHtml += renderDayRow(otherWk.profile_drop_c, Array.isArray(otherWk.observed) ? otherWk.observed : null, false);
      }
      dayGrid.innerHTML = cardsHtml;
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
        sub: NP.isHwControllable()
          ? `${hwModeName(hw.demand_mode || "normal")} (${hw.strategy === "vv_ai" ? "VV-AI" : t("lbl_price_part")})`
          : t("hw_controlled_by_pump"),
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

    const isEnHist = state.lang === "en";
    const fmtH = (val, digits = 1) => {
      const s = Number(val || 0).toFixed(digits);
      return isEnHist ? s : s.replace(".", ",");
    };
    const ps = state.periodStats || {
      hours: Number(state.historyHours || 24),
      covered_hours: Number(st.total_hours_24h || 24),
      compressor_starts: Number(st.compressor_starts_24h || 0),
      heating_hours: Number(st.heating_hours_24h || 0),
      hotwater_hours: Number(st.hotwater_hours_24h || 0),
      heater_hours: Number(st.heater_hours_24h || 0),
      aux_heater_kwh: st.aux_heater_kwh_24h,
      aux_heater_kwh_estimated: st.aux_heater_kwh_24h_estimated,
      aux_heater_kwh_is_estimated: st.aux_heater_kwh_24h === null && st.aux_heater_kwh_24h_estimated !== null,
      heater_power_mapped: st.heater_power_mapped,
    };
    const pHours = Number(ps.hours || state.historyHours || 24);
    const coveredH = Math.max(0, Number(ps.covered_hours || 0));
    const periodLbl = pHours >= 168
      ? (isEnHist ? "7 days" : "7 dygn")
      : `${pHours} h`;
    const covNote = coveredH < pHours * 0.95 && coveredH > 0
      ? (pHours >= 48
          ? ` (${isEnHist ? "data for" : "mätdata för"} ${fmtH(coveredH / 24, 1)} ${isEnHist ? "days" : "dygn"})`
          : ` (${isEnHist ? "data for" : "mätdata för"} ${fmtH(coveredH, 1)} h)`)
      : "";
    const histSub = document.getElementById("history24hSummarySub");
    if (histSub) {
      const startsCnt = Number(ps.compressor_starts || 0);
      const startWord = startsCnt === 1 ? "start" : (isEnHist ? "starts" : "starter");
      const hHours = Number(ps.heater_hours || 0);
      let heaterTxt;
      if (hHours <= 0) {
        heaterTxt = isEnHist ? "electric heater 0 h" : "elpatron 0 h";
      } else if (ps.aux_heater_kwh !== null && ps.aux_heater_kwh !== undefined && Number.isFinite(Number(ps.aux_heater_kwh))) {
        heaterTxt = `${isEnHist ? "electric heater" : "elpatron"} ${fmtH(hHours, 1)} h (${fmtH(ps.aux_heater_kwh, 1)} kWh)`;
      } else if (ps.aux_heater_kwh_estimated !== null && ps.aux_heater_kwh_estimated !== undefined && Number.isFinite(Number(ps.aux_heater_kwh_estimated))) {
        heaterTxt = `${isEnHist ? "electric heater" : "elpatron"} ${fmtH(hHours, 1)} h (${fmtH(ps.aux_heater_kwh_estimated, 1)} kWh ${t("heater_kwh_est")})`;
      } else {
        heaterTxt = `${isEnHist ? "electric heater" : "elpatron"} ${fmtH(hHours, 1)} h`;
      }
      const headLead = `${isEnHist ? "Last" : "Senaste"} ${periodLbl}${covNote}: `;
      const segs = [
        `<span class="nowrap">${escapeHtml(`${startsCnt} ${startWord}`)}</span>`,
        `<span class="nowrap">${escapeHtml(`${isEnHist ? "heating" : "värme"} ${fmtH(ps.heating_hours, 1)} h`)}</span>`,
        `<span class="nowrap">${escapeHtml(`${isEnHist ? "hot water" : "varmvatten"} ${fmtH(ps.hotwater_hours, 1)} h`)}</span>`,
        `<span class="nowrap">${escapeHtml(heaterTxt)}</span>`,
      ];
      histSub.innerHTML = `${escapeHtml(headLead)}${segs.join(" · ")}`;
    }
    const yEl = document.getElementById("historyYesterdayAux");
    if (yEl) {
      const days = (state.dailyHistory && state.dailyHistory.days) || [];
      const yDate = new Date();
      yDate.setDate(yDate.getDate() - 1);
      const yStr = `${yDate.getFullYear()}-${String(yDate.getMonth() + 1).padStart(2, "0")}-${String(yDate.getDate()).padStart(2, "0")}`;
      const yesterday = days.find((d) => d.day === yStr) || null;
      const yKwh = yesterday ? yesterday.heater_kwh : null;
      if (yKwh !== null && yKwh !== undefined && !Number.isNaN(Number(yKwh))) {
        const yNum = Number(yKwh);
        const yFmt = yNum === 0 ? "0" : fmtH(yNum, 1);
        yEl.textContent = isEnHist
          ? `Yesterday (full day): electric heater ${yFmt} kWh`
          : `Igår (hela dygnet): elpatron ${yFmt} kWh`;
        yEl.hidden = false;
      } else {
        yEl.textContent = "";
        yEl.hidden = true;
      }
    }

    const distEl = document.getElementById("runtimeDistBar");
    if (distEl) {
      const heatH = Math.max(0, Number(ps.heating_hours || 0));
      const hwH = Math.max(0, Number(ps.hotwater_hours || 0));
      const heaterH = Math.max(0, Number(ps.heater_hours || 0));
      const totH = Math.max(0.01, coveredH, heatH + hwH);
      const heatPct = Math.round((heatH / totH) * 100);
      const hwPct = Math.round((hwH / totH) * 100);
      const idlePct = Math.max(0, 100 - heatPct - hwPct);
      const heaterPct = Math.min(100, Math.round((heaterH / totH) * 100));
      distEl.innerHTML = `
        <div class="runtime-dist-track">
          ${heatPct > 0 ? `<div class="runtime-dist-heat" style="width: ${heatPct}%;"></div>` : ""}
          ${hwPct > 0 ? `<div class="runtime-dist-hw" style="width: ${hwPct}%;"></div>` : ""}
        </div>
        <div class="runtime-dist-labels">
          <span><i class="legend-swatch" style="background: #ff9f0a; width: 9px; height: 9px;"></i> ${escapeHtml(t("dist_heat"))}: <strong>${heatPct}%</strong> (${fmtH(heatH, 1)} h)</span>
          <span><i class="legend-swatch" style="background: #30d158; width: 9px; height: 9px;"></i> ${escapeHtml(t("dist_hw"))}: <strong>${hwPct}%</strong> (${fmtH(hwH, 1)} h)</span>
          <span><i class="legend-swatch" style="background: rgba(142,150,168,0.4); width: 9px; height: 9px;"></i> ${escapeHtml(t("dist_idle"))}: <strong>${idlePct}%</strong></span>
        </div>
        ${heaterH > 0.05 ? `<div class="runtime-dist-track" style="height: 6px; margin-top: 6px;">
          <div class="runtime-dist-heater" style="width: ${Math.max(1, heaterPct)}%;"></div>
        </div>
        <div class="runtime-dist-labels">
          <span><i class="legend-swatch" style="background: #ff453a; width: 9px; height: 9px;"></i> ${escapeHtml(t("dist_heater"))}: <strong>${heaterPct}%</strong> (${fmtH(heaterH, 1)} h)</span>
        </div>` : ""}`;
    }
    NP.renderEnergyWindows();
  }


  // v1.9.25: one line on what the curve assessment is based on.
  NP.curveFitLine = function curveFitLine(adv, isEn) {
    const f = (adv && adv.curve_fit) || {};
    if (f.status === "no_data" || f.status === "no_indoor" || !f.status) {
      return isEn ? "Curve assessment needs an indoor sensor" : "Kurvbedömning kräver en innegivare";
    }
    if (f.status === "too_little") {
      return isEn ? `Curve assessment: collecting data (${f.days} of 5 days)` : `Kurvbedömning: samlar mätdata (${f.days} av 5 dygn)`;
    }
    return isEn
      ? `Curve judged from ${f.days} days of measurements`
      : `Kurvan bedömd från ${f.days} dygns mätdata`;
  };

  NP.renderAll = function renderAll() {
    const { state, t } = NP;
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      el.setAttribute("placeholder", t(el.dataset.i18nPlaceholder));
    });
    const prof = (state.config && state.config.pump_profile) || {};
    // v1.9.23: a ground pump shows Ventilation only with an FLM that is
    // actually connected (one of its entities mapped), so an F1245
    // without FLM never gets an empty tab.
    const ents = (state.config && state.config.entities) || {};
    const flmMapped = ["exhaust_temp", "extract_temp", "fan_speed_mode"].some((k) => String(ents[k] || "").trim());
    const showFan = prof.pump_type === "exhaust" || (prof.pump_type === "ground" && Boolean(prof.has_flm) && flmMapped);
    document.getElementById("navTabFan").style.display = showFan ? "inline-flex" : "none";
    if (!showFan && state.activeTab === "fan") {
      activateTab("overview");
    }
    NP.updateSaveBarVisibility();
    updateThemeButton();
    NP.renderLiveViews();
  };

  NP.renderLiveViews = function renderLiveViews() {
    const { state, t, hwModeName, escapeHtml } = NP;
    if (!state.config) return;
    const prof = state.config.pump_profile || {};
    document.getElementById("headerModelTitle").textContent = `NibePilot • ${prof.model_name || "Nibe"}`;
    const verPrefix = state.appVersion ? `v${state.appVersion} • ` : "";
    document.getElementById("headerConnSubtitle").textContent = state.haInfo.connected
      ? `${verPrefix}${t("subtitle_connected")} (${state.haInfo.location_name || ""})`
      : `${verPrefix}${t("subtitle_demo")}`;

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
    const tot = comb.offset_s1 !== undefined ? Number(comb.offset_s1) : 0;
    const isEn = state.lang === "en";
    const writeBlocked = Boolean(ev.write_blocked);
    const actualOff = tel.current_offset_s1 !== null && tel.current_offset_s1 !== undefined ? Number(tel.current_offset_s1) : null;
    const stLang = ev.status && (isEn ? ev.status.en : ev.status.sv);

    // v1.9.56: plain-language headline + optional mode note, why/hotwater lines, and muted details row.
    const summaryEl = document.getElementById("decisionSummaryText");
    if (summaryEl) {
      summaryEl.textContent = "";
      const hlTxt = (stLang && stLang.headline) || "";
      summaryEl.appendChild(document.createTextNode(hlTxt));
      const modeNote = (stLang && stLang.mode_note) || "";
      if (modeNote) {
        const noteSpan = document.createElement("span");
        noteSpan.className = "decision-mode-note";
        noteSpan.textContent = modeNote;
        summaryEl.appendChild(noteSpan);
      }
    }
    const nowEl = document.getElementById("decisionNowText");
    if (nowEl) {
      nowEl.textContent = "";
      const whyTxt = (stLang && stLang.why) || "";
      const hwTxt = (stLang && stLang.hotwater) || "";
      if (whyTxt) {
        const whyDiv = document.createElement("div");
        whyDiv.className = "decision-why";
        whyDiv.textContent = whyTxt;
        nowEl.appendChild(whyDiv);
      }
      if (hwTxt) {
        const hwDiv = document.createElement("div");
        hwDiv.className = "decision-hw";
        hwDiv.textContent = hwTxt;
        nowEl.appendChild(hwDiv);
      }
      nowEl.hidden = !whyTxt && !hwTxt;
    }
    const detailsEl = document.getElementById("decisionDetailsText");
    if (detailsEl) {
      const detTxt = (stLang && stLang.details) || "";
      detailsEl.textContent = detTxt;
      detailsEl.hidden = !detTxt;
    }

    // v1.9.56 (A6): chips use post-guard values so Base + parts always equal Calculated.
    const fmtChip = (val, signed = true, wholeIfStep1 = false) => {
      const num = Number(val);
      if (!Number.isFinite(num)) return "0";
      const step = Number(comb.effective_offset_step_s1 || 1);
      const isZero = Math.abs(num) < 0.05;
      if (isZero) return "0";
      let txt;
      if (wholeIfStep1 && step >= 0.99 && Math.abs(num - Math.round(num)) < 0.05) {
        const ri = Math.round(num);
        txt = signed ? (ri > 0 ? `+${ri}` : `\u2212${Math.abs(ri)}`) : String(ri);
      } else {
        const fixed = Math.abs(num).toFixed(1);
        const sign = num < 0 ? "\u2212" : (signed ? "+" : "");
        txt = `${sign}${fixed}`;
      }
      return isEn ? txt : txt.replace(".", ",");
    };

    const ind = comb.indoor_applied_s1 !== undefined ? Number(comb.indoor_applied_s1) : Number((ev.indoor && ev.indoor.offset_s1) || 0);
    const wea = comb.weather_applied !== undefined ? Number(comb.weather_applied) : Number((ev.weather && ev.weather.offset) || 0);
    const pri = comb.price_applied !== undefined ? Number(comb.price_applied) : Number((ev.price && ev.price.offset) || 0);
    const guardAdj = Number(comb.away_curve_adj || 0) + Number(comb.peak_curve_adj || 0);
    const baseOff =
      comb.base_offset_s1 !== undefined
        ? Number(comb.base_offset_s1)
        : Number((state.config.pump_settings && state.config.pump_settings.base_offset_s1) || 0);
    const calcOff = comb.raw_s1 !== undefined ? Number(comb.raw_s1) : tot;
    const hasActualOff = actualOff !== null && Number.isFinite(actualOff);
    const curveNowTxt = hasActualOff ? fmtChip(actualOff, true, true) : "\u2013";
    const calcLbl = comb.limited ? t("lbl_calculated_limit_part") : t("lbl_calculated_part");

    let chipsHtml = "";
    if (Math.abs(baseOff) >= 0.05) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_base_part"))} ${escapeHtml(fmtChip(baseOff))}</span>`;
    }
    if (state.config.indoor && state.config.indoor.enabled) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_indoor_part"))} ${escapeHtml(fmtChip(ind))}</span>`;
    }
    if (state.config.weather && state.config.weather.enabled) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_weather_part"))} ${escapeHtml(fmtChip(wea))}</span>`;
    }
    if (state.config.price && state.config.price.enabled) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_price_part"))} ${escapeHtml(fmtChip(pri))}</span>`;
    }
    if (Math.abs(guardAdj) >= 0.05) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_guard_part"))} ${escapeHtml(fmtChip(guardAdj))}</span>`;
    }
    chipsHtml += `<span class="chip chip-total">${escapeHtml(calcLbl)} ${escapeHtml(fmtChip(calcOff))}</span>`;
    chipsHtml += `<span class="chip chip-total">${escapeHtml(t("lbl_curve_now_part"))} ${escapeHtml(curveNowTxt)}</span>`;
    // Only the hold time leads to a change. In the dead band or a freeze the curve stays put.
    const govHolds = Boolean(comb.governor_status && comb.governor_status.s1 === "hold") && !comb.watchdog_active;
    const govWait = govHolds && comb.governor_waiting !== null && comb.governor_waiting !== undefined ? Number(comb.governor_waiting) : null;
    const headingTarget =
      hasActualOff && Math.abs(actualOff - tot) >= 0.05
        ? tot
        : (hasActualOff && govWait !== null && Number.isFinite(govWait) && Math.abs(govWait - actualOff) >= 0.05 ? govWait : null);
    if (state.config.operation_mode === "active" && !writeBlocked && headingTarget !== null) {
      chipsHtml += `<span class="chip">${escapeHtml(t("lbl_heading_to_part"))} ${escapeHtml(fmtChip(headingTarget, true, true))}</span>`;
    }
    if (writeBlocked) {
      chipsHtml += `<span class="chip chip-guard" style="border-color: var(--red, #ff453a); color: var(--red, #ff453a);">⛔ ${escapeHtml(isEn ? "Writes blocked" : "Skrivning blockerad")}</span>`;
    }
    const systemsCount = Math.max(1, Math.min(4, Number(prof.climate_systems || 1)));
    for (let z = 2; z <= systemsCount; z++) {
      const zOff = comb[`offset_s${z}`];
      if (zOff !== null && zOff !== undefined) {
        chipsHtml += `<span class="chip chip-total">S${z}: ${escapeHtml(fmtChip(zOff, true, true))} K</span>`;
      }
    }
    chipsHtml += `<span class="chip">${escapeHtml(t("lbl_hw_chip"))}: ${escapeHtml(
      NP.isHwControllable() ? hwModeName(hw.demand_mode || "normal") : t("hw_controlled_by_pump")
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
    if (NP.renderMyuplinkSmartPriceRec) NP.renderMyuplinkSmartPriceRec();
    NP.renderDirectPumpControls();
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
        sub: NP.curveFitLine(adv, isEn),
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
      // v1.9.25: the curve is judged from measured data (NIBE's own
      // rule: slope if the room follows the weather, offset if it is
      // consistently off), not from a fixed rule-of-thumb range.
      sub.textContent = NP.curveFitLine(adv, isEn);
    }
    const listEl = document.getElementById("advisorCardsList");
    if (listEl) {
      listEl.innerHTML = (adv.cards || [])
        .map((c) => {
          const cls = c.level === "ok" ? "is-ok" : c.level === "warn" ? "is-warn" : "";
          const icon = c.level === "ok" ? "✅" : c.level === "warn" ? "⚠️" : c.level === "info" ? "ℹ️" : "💡";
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
    NP.renderDiagnostics();
    renderAdvisorTab();
    redrawVisibleCharts();
  };

  document.addEventListener("DOMContentLoaded", init);
})();
