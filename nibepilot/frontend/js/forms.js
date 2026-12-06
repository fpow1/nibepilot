/* NibePilot Progressive-Disclosure Forms & Categorized Entity Mapper */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  function toggleField(path, labelKey, val, isMaster = false, descKey = "") {
    const { t, escapeHtml } = NP;
    return `
      <div class="toggle-row ${isMaster ? "master-toggle" : ""}">
        <div class="toggle-label-stack">
          <span class="toggle-label-wrap">
            <span>${escapeHtml(t(labelKey))}</span>
            <button type="button" class="help-badge" data-help-key="${escapeHtml(path)}" title="?">?</button>
          </span>
          ${descKey ? `<div class="field-desc">${escapeHtml(t(descKey))}</div>` : ""}
        </div>
        <label class="switch">
          <input type="checkbox" data-cfg-bool="${escapeHtml(path)}" ${val ? "checked" : ""} />
          <span class="slider"></span>
        </label>
      </div>`;
  }

  function subFeatureBox(path, labelKey, isEnabled, innerFieldsHtml, descKey = "") {
    return `
      <div class="sub-feature-box">
        ${toggleField(path, labelKey, isEnabled, false, descKey)}
        ${isEnabled && innerFieldsHtml ? `<div class="sub-feature-body"><div class="slider-stack">${innerFieldsHtml}</div></div>` : ""}
      </div>`;
  }

  function advSection(advId, innerHtml) {
    const { state, t, escapeHtml } = NP;
    const isOpen = Boolean(state.openAdvSections[advId]);
    return `
      <details class="adv-disclosure" data-adv-id="${escapeHtml(advId)}" ${isOpen ? "open" : ""}>
        <summary>${escapeHtml(t("adv_tuning_label"))}</summary>
        <div class="adv-body">${innerHtml}</div>
      </details>`;
  }

  function numField(path, labelKey, val, step = "0.1") {
    const { t, escapeHtml } = NP;
    return `
      <div class="field">
        <label>${escapeHtml(t(labelKey))}</label>
        <input type="number" step="${escapeHtml(step)}" data-cfg-num="${escapeHtml(path)}" value="${escapeHtml(val ?? 0)}" />
      </div>`;
  }

  function sliderField(path, labelKey, val, min, max, step, unit = "", plusSign = false, descKey = "") {
    const { t, escapeHtml } = NP;
    const nVal = Number(val ?? min);
    const digits = Number(step) < 0.1 ? 2 : Number(step) < 1 ? 1 : 0;
    const pct = Math.max(0, Math.min(100, ((nVal - min) / Math.max(1e-6, max - min)) * 100));
    const sign = plusSign && nVal > 0 ? "+" : "";
    const disp = `${sign}${nVal.toFixed(digits)}${unit}`;
    return `
      <div class="slider-field">
        <div class="slider-header">
          <label>${escapeHtml(t(labelKey))}</label>
          <span class="slider-val-badge">${escapeHtml(disp)}</span>
        </div>
        ${descKey ? `<div class="field-desc">${escapeHtml(t(descKey))}</div>` : ""}
        <input type="range" class="apple-range" min="${min}" max="${max}" step="${step}" value="${nVal}"
               data-cfg-num="${escapeHtml(path)}" data-unit="${escapeHtml(unit)}"
               data-plus="${plusSign ? "1" : "0"}" data-digits="${digits}"
               style="--pct: ${pct.toFixed(1)}%;" />
      </div>`;
  }

  function selectField(path, labelKey, val, options) {
    const { t, escapeHtml } = NP;
    const optsHtml = options
      .map(
        ([ov, ol]) =>
          `<option value="${escapeHtml(ov)}" ${String(val) === String(ov) ? "selected" : ""}>${escapeHtml(ol)}</option>`
      )
      .join("");
    return `
      <div class="field">
        <label>${escapeHtml(t(labelKey))}</label>
        <select data-cfg-str="${escapeHtml(path)}">${optsHtml}</select>
      </div>`;
  }

  function collapsedHint() {
    const { t, escapeHtml } = NP;
    return `<div class="collapsed-hint">${escapeHtml(t("status_off_collapsed"))}</div>`;
  }

  NP.getActiveEntityDefs = function getActiveEntityDefs() {
    const c = NP.state.config;
    if (!c) return [];
    const prof = c.pump_profile || {};
    const ptype = prof.pump_type || "ground";
    const cprType = prof.compressor_type || "on_off";
    const systemsCount = Math.max(1, Math.min(4, Number(prof.climate_systems || 1)));
    const boreholes = Math.max(1, Math.min(2, Number(prof.boreholes || 1)));
    const hasVent = ptype === "exhaust" || (ptype === "ground" && prof.has_flm);
    const hwStrategy = c.hotwater.strategy || "vv_ai";
    const rmuEnabled = Boolean(c.rmu40 && c.rmu40.enabled);

    const defs = [
      // Category 1: Temperature Sensors
      ["temps", "outdoor_temp", "BT1 Utetemperatur (40004)", true],
      ["temps", "supply_temp_s1", "BT2 Framledning S1 (40008)", true],
      ["temps", "return_temp", "BT3 Returledning (40012)", true],
      ["temps", "calc_supply_s1", "Beräknad framledning S1 (43009)", true],
      ["temps", "supply_temp_s2", "BT2 Framledning S2 (40007)", systemsCount >= 2],
      ["temps", "calc_supply_s2", "Beräknad framledning S2 (43008)", systemsCount >= 2],
      ["temps", "supply_temp_s3", "BT2 Framledning S3 (40006)", systemsCount >= 3],
      ["temps", "calc_supply_s3", "Beräknad framledning S3 (43007)", systemsCount >= 3],
      ["temps", "supply_temp_s4", "BT2 Framledning S4 (40005)", systemsCount >= 4],
      ["temps", "calc_supply_s4", "Beräknad framledning S4 (43006)", systemsCount >= 4],
      ["temps", "brine_in", boreholes >= 2 ? "Borrhål 1 in / BT10 (40015)" : "BT10 Köldbärare In (40015)", ptype === "ground"],
      ["temps", "brine_out", boreholes >= 2 ? "Borrhål 1 ut / BT11 (40016)" : "BT11 Köldbärare Ut (40016)", ptype === "ground"],
      ["temps", "brine_in_2", "Borrhål 2 in", ptype === "ground" && boreholes >= 2],
      ["temps", "brine_out_2", "Borrhål 2 ut", ptype === "ground" && boreholes >= 2],
      ["temps", "exhaust_temp", "BT20 Frånluft (40025)", hasVent],
      ["temps", "extract_temp", "BT21 Avluft (40026)", hasVent],
      ["temps", "evaporator_temp", "BT16 Förångare / Utedel (40020)", ptype === "air_water"],

      // Category 2: Writable Nibe Control Registers
      ["writes", "curve_offset_s1", "Kurvjustering S1 (47011)", true],
      ["writes", "curve_offset_s2", "Kurvjustering S2 (47010)", systemsCount >= 2],
      ["writes", "curve_offset_s3", "Kurvjustering S3 (47009)", systemsCount >= 3],
      ["writes", "curve_offset_s4", "Kurvjustering S4 (47008)", systemsCount >= 4],
      ["writes", "heat_curve_write_s1", "Värmekurva S1 (47007)", true],
      ["writes", "heat_curve_write_s2", "Värmekurva S2 (47006)", systemsCount >= 2],
      ["writes", "heat_curve_write_s3", "Värmekurva S3 (47005)", systemsCount >= 3],
      ["writes", "heat_curve_write_s4", "Värmekurva S4 (47004)", systemsCount >= 4],
      ["writes", "stop_heating_write", "Stopp av värme / Sommargräns (47375)", true],
      ["writes", "stop_additive_write", "Stopp av tillsats (47376)", true],
      ["writes", "allow_heating_switch", "Tillåt värme / Sommarläge (47371)", true],
      ["writes", "degree_minutes_write", "Gradminuter Skrivbar (43005)", true],
      ["writes", "fan_speed_mode", "Fläkthastighet Select (47260)", hasVent],
      ["writes", "rmu40_sensor_s1", "Virtuell RMU-40 S1 (10060)", rmuEnabled],
      ["writes", "rmu40_sensor_s2", "Virtuell RMU-40 S2 (10160)", rmuEnabled && systemsCount >= 2],
      ["writes", "rmu40_sensor_s3", "Virtuell RMU-40 S3 (10260)", rmuEnabled && systemsCount >= 3],
      ["writes", "rmu40_sensor_s4", "Virtuell RMU-40 S4 (10360)", rmuEnabled && systemsCount >= 4],

      // Category 3: Pumps, Compressor & Runtime
      ["pumps", "degree_minutes", "Gradminuter Sensor (43005)", true],
      ["pumps", "dm_start_heating", "Start kompressor GM (47206)", true],
      ["pumps", "supply_pump_speed", "GP1 Värmebärarpump % (43437)", true],
      ["pumps", "brine_pump_speed", "GP2 Köldbärarpump % (43439)", ptype === "ground"],
      ["pumps", "compressor_state", "Kompressorstatus PÅ/AV EP14 (43427)", cprType === "on_off"],
      ["pumps", "compressor_freq", "Kompressorfrekvens Hz (43136)", cprType === "inverter"],
      ["pumps", "heater_power", "Tillsatseffekt / Elpatron kW (43084)", true],
      ["pumps", "priority_mode", "Prioritet / Växelventil (43086)", true],
      ["pumps", "alarm_number", "Larmstatus / Alarm (45001 / 31976 / binary_sensor)", true],

      // Category 4: Hot Water
      ["hw", "hotwater_top", "BT7 Varmvatten Topp (40013)", true],
      ["hw", "hotwater_charging", "BT6 Varmvatten Laddning (40014)", true],
      ["hw", "hotwater_demand_mode", "Varmvattenläge Select (47041)", true],
      ["hw", "hotwater_temp_lux", "Tillfällig Lyx / Extra VV (48132)", true],
      ["hw", "hotwater_period", "VV Periodtid / Blockering (47134)", hwStrategy === "vv_ai"],
      ["hw", "hw_stop_eco", "VV Stopptemp Ekonomi (47049)", hwStrategy === "vv_ai"],
      ["hw", "hw_stop_normal", "VV Stopptemp Normal (47048)", hwStrategy === "vv_ai"],
      ["hw", "hw_stop_lux", "VV Stopptemp Lyx (47047)", hwStrategy === "vv_ai"],

      // Category 5: Home Sensors (Indoor, Price, Weather, Air)
      ["home", "room_sensor_use_s1", "Rumsgivare styr S1 (47394)", true],
      ["home", "room_sensor_factor_s1", "Rumsgivarfaktor S1 (47402)", true],
      ["home", "room_sensor_use_s2", "Rumsgivare styr S2 (47393)", systemsCount >= 2],
      ["home", "room_sensor_factor_s2", "Rumsgivarfaktor S2 (47401)", systemsCount >= 2],
      ["home", "room_sensor_use_s3", "Rumsgivare styr S3 (47392)", systemsCount >= 3],
      ["home", "room_sensor_factor_s3", "Rumsgivarfaktor S3 (47400)", systemsCount >= 3],
      ["home", "room_sensor_use_s4", "Rumsgivare styr S4 (47391)", systemsCount >= 4],
      ["home", "room_sensor_factor_s4", "Rumsgivarfaktor S4 (47399)", systemsCount >= 4],
      ["home", "indoor_temp_s1", "Inomhusgivare S1 (sensor.*)", true],
      ["home", "indoor_temp_s2", "Inomhusgivare S2 (sensor.*)", systemsCount >= 2],
      ["home", "indoor_temp_s3", "Inomhusgivare S3 (sensor.*)", systemsCount >= 3],
      ["home", "indoor_temp_s4", "Inomhusgivare S4 (sensor.*)", systemsCount >= 4],
      ["home", "extra_room_1", "Extra rumsgivare / Övervåning (sensor.*)", true],
      ["home", "extra_room_2", "Extra rumsgivare / Källare (sensor.*)", true],
      ["home", "price_sensor", "Elprissensor (Nord Pool / Tibber)", true],
      ["home", "house_power_sensor", "Effektmätare hus (Tibber Pulse / P1, minus = export)", true],
      ["home", "weather_entity", "Väderentitet (weather.*)", true],
      ["home", "co2_sensor", "CO₂-givare (ppm)", hasVent],
      ["home", "humidity_sensor", "Fuktgivare badrum (% RH)", hasVent],
      ["home", "away_mode_entity", "Bortaläge (Switch / Input Boolean)", true],
    ];

    return defs.filter(([, , , show]) => Boolean(show));
  };

  function entityStatusBadgeHtml(mappedEid) {
    const { state, t, escapeHtml } = NP;
    const eid = (mappedEid || "").trim();
    if (!eid) {
      return `<span class="ent-live-pill ent-live-empty">○ ${escapeHtml(t("ent_unmapped"))}</span>`;
    }
    const found = (state.entitiesCatalog || []).find((e) => e.entity_id === eid);
    if (!found) {
      return `<span class="ent-live-pill ent-live-err">⚠ ${escapeHtml(t("ent_missing"))}</span>`;
    }
    const st = String(found.state ?? "").trim();
    if (!st || st.toLowerCase() === "unavailable" || st.toLowerCase() === "unknown") {
      return `<span class="ent-live-pill ent-live-err">⚠ ${escapeHtml(st || t("ent_missing"))}</span>`;
    }
    const unit = found.unit ? ` ${found.unit}` : "";
    return `<span class="ent-live-pill ent-live-ok">● ${escapeHtml(st + unit)}</span>`;
  }

  NP.renderEntitiesListOnly = function renderEntitiesListOnly() {
    const { state, t, escapeHtml } = NP;
    const c = state.config;
    if (!c) return;

    const activeDefs = NP.getActiveEntityDefs();
    const mappedCount = activeDefs.filter(([, ek]) => Boolean((c.entities[ek] || "").trim())).length;
    const subEl = document.getElementById("entitiesSummarySubtitle");
    if (subEl) {
      subEl.textContent = `${mappedCount} / ${activeDefs.length} ${t("ent_connected_count")}`;
    }

    const q = (state.entitySearchQuery || "").trim().toLowerCase();
    const catTitles = {
      temps: t("ent_cat_temps"),
      writes: t("ent_cat_writes"),
      pumps: t("ent_cat_pumps"),
      hw: t("ent_cat_hw"),
      home: t("ent_cat_home"),
    };

    let html = "";
    ["temps", "writes", "pumps", "hw", "home"].forEach((catKey) => {
      const items = activeDefs.filter(([cat, ek, label]) => {
        if (cat !== catKey) return false;
        if (!q) return true;
        const curVal = (c.entities[ek] || "").toLowerCase();
        return ek.toLowerCase().includes(q) || label.toLowerCase().includes(q) || curVal.includes(q);
      });
      if (!items.length) return;

      html += `
        <div class="entity-category">
          <h3 class="entity-category-title">${escapeHtml(catTitles[catKey])}</h3>
          <div class="form-grid">
            ${items
              .map(([_, ek, label]) => {
                const curVal = c.entities[ek] || "";
                return `
                  <div class="field">
                    <div class="field-label-row">
                      <label>${escapeHtml(label)}</label>
                      ${entityStatusBadgeHtml(curVal)}
                    </div>
                    <input type="text" list="haEntitiesDatalist" data-cfg-str="entities.${escapeHtml(ek)}" value="${escapeHtml(curVal)}" placeholder="entity_id..." />
                  </div>`;
              })
              .join("")}
          </div>
        </div>`;
    });

    document.getElementById("formEntities").innerHTML =
      html || `<div class="collapsed-hint">Inga entiteter matchar sökningen.</div>`;
  };

  NP.renderFormsFromConfig = function renderFormsFromConfig() {
    const { state, t, api, showToast, escapeHtml } = NP;
    const c = state.config;
    if (!c) return;

    const prof = c.pump_profile || {};
    const ptype = prof.pump_type || "ground";
    const cprType = prof.compressor_type || "on_off";
    const systemsCount = Math.max(1, Math.min(4, Number(prof.climate_systems || 1)));
    const hwStrategy = c.hotwater.strategy || "vv_ai";

    // ----------------------------------------------------------------
    // 0. QUICK MODES SETTINGS (Sommarläge & Bortaläge setback options)
    // ----------------------------------------------------------------
    const qm = c.quick_modes || {};
    const qmEl = document.getElementById("formQuickModes");
    if (qmEl) {
      qmEl.innerHTML =
        `<div class="slider-stack">` +
        sliderField("quick_modes.away_curve_drop_k", "lbl_away_curve_drop", qm.away_curve_drop_k ?? 2.0, 0.5, 6.0, 0.5, " K") +
        selectField("quick_modes.away_hw_mode", "lbl_away_hw_mode", qm.away_hw_mode || "economy", [
          ["economy", t("opt_away_hw_eco")],
          ["blocked", t("opt_away_hw_blocked")],
          ["unchanged", t("opt_away_hw_unchanged")],
        ]) +
        `</div>`;
    }

    // ----------------------------------------------------------------
    // 1. INDOOR (1-Column Apple Sliders, Inline Micro-Copy & Gain Visible!)
    // ----------------------------------------------------------------
    let indoorBody = collapsedHint();
    if (c.indoor.enabled) {
      let extraZoneIndoor = "";
      for (let z = 2; z <= systemsCount; z++) {
        extraZoneIndoor +=
          sliderField(`indoor.target_s${z}`, `lbl_target_s${z}`, c.indoor[`target_s${z}`] ?? 20.0, 16, 26, 0.1, " °C") +
          sliderField(`indoor.gain_s${z}`, `lbl_gain_s${z}`, c.indoor[`gain_s${z}`] ?? 2.0, 0.5, 5.0, 0.1, " K/°");
      }
      indoorBody =
        `<div class="slider-stack">` +
        sliderField("indoor.target_s1", "lbl_target_s1", c.indoor.target_s1, 16, 26, 0.1, " °C", false, "desc_target_s1") +
        sliderField("indoor.gain_s1", "lbl_gain_s1", c.indoor.gain_s1, 0.5, 5.0, 0.1, " K/°", false, "desc_gain_s1") +
        extraZoneIndoor +
        sliderField("indoor.away_drop_c", "lbl_away_drop", c.indoor.away_drop_c, 0, 6, 0.5, " °C", false, "desc_away_drop") +
        `</div>` +
        subFeatureBox(
          "indoor.dm_brake_enabled",
          "lbl_dm_brake",
          c.indoor.dm_brake_enabled,
          sliderField("indoor.dm_slow_diff_c", "lbl_dm_slow_diff", c.indoor.dm_slow_diff_c, 0.1, 2.0, 0.1, " °C", true) +
            sliderField("indoor.dm_slow_target", "lbl_dm_slow_target", c.indoor.dm_slow_target, -150, 0, 5, " GM"),
          "desc_dm_brake"
        ) +
        subFeatureBox(
          "indoor.dm_reset_enabled",
          "lbl_dm_reset",
          c.indoor.dm_reset_enabled,
          sliderField("indoor.dm_stop_diff_c", "lbl_dm_stop_diff", c.indoor.dm_stop_diff_c, 0.3, 3.0, 0.1, " °C", true),
          "desc_dm_reset"
        ) +
        advSection(
          "indoor_adv",
          `<div class="slider-stack">` +
            sliderField("indoor.deadband_c", "lbl_deadband", c.indoor.deadband_c, 0.0, 1.0, 0.05, " °C") +
            sliderField("indoor.max_indoor_offset", "lbl_max_indoor_off", c.indoor.max_indoor_offset, 0.5, 6.0, 0.5, " K", true) +
            `</div>`
        );
    }
    document.getElementById("formIndoor").innerHTML =
      toggleField("indoor.enabled", "sec_indoor_enable", c.indoor.enabled, true) + indoorBody;

    // ----------------------------------------------------------------
    // 2. WEATHER FORECAST (1-Column Sliders + Wind & Sun collapse cleanly)
    // ----------------------------------------------------------------
    let weatherBody = collapsedHint();
    if (c.weather.enabled) {
      weatherBody =
        `<div class="slider-stack">` +
        selectField("weather.source", "lbl_weather_source", c.weather.source, [
          ["auto", "Auto (SMHI/Open-Meteo + HA)"],
          ["coordinates", "SMHI / Open-Meteo (Koordinater)"],
          ["ha_entity", "Endast Home Assistant weather.*"],
        ]) +
        sliderField("weather.lookahead_hours", "lbl_lookahead_h", c.weather.lookahead_hours, 1, 16, 1, " h", false, "desc_lookahead") +
        `</div>` +
        subFeatureBox(
          "weather.wind_enabled",
          "lbl_wind_enable",
          c.weather.wind_enabled,
          sliderField("weather.wind_threshold_ms", "lbl_wind_thresh", c.weather.wind_threshold_ms, 2, 15, 0.5, " m/s") +
            sliderField("weather.wind_max_outdoor_c", "lbl_wind_max_out", c.weather.wind_max_outdoor_c, 0, 15, 1, " °C"),
          "desc_wind"
        ) +
        subFeatureBox(
          "weather.sun_enabled",
          "lbl_sun_enable",
          c.weather.sun_enabled,
          sliderField("weather.solar_threshold_wm2", "lbl_solar_thresh", c.weather.solar_threshold_wm2, 50, 600, 10, " W/m²") +
            sliderField("weather.max_sun_reduction", "lbl_max_sun_red", c.weather.max_sun_reduction, 0.5, 5.0, 0.5, " K"),
          "desc_sun"
        ) +
        advSection(
          "weather_adv",
          `<div class="slider-stack">` +
            sliderField("weather.temp_factor", "lbl_temp_factor", c.weather.temp_factor, 0.2, 2.0, 0.05, "×") +
            (c.weather.wind_enabled ? sliderField("weather.wind_factor", "lbl_wind_factor", c.weather.wind_factor, 0.2, 2.5, 0.05, "×") : "") +
            (c.weather.sun_enabled ? numField("weather.sun_factor", "lbl_sun_factor", c.weather.sun_factor, "0.001") : "") +
            sliderField("weather.max_weather_offset", "lbl_max_weather_off", c.weather.max_weather_offset, 0.5, 6.0, 0.5, " K", true) +
            `</div>`
        );
    }
    document.getElementById("formWeather").innerHTML =
      toggleField("weather.enabled", "sec_weather_enable", c.weather.enabled, true) + weatherBody;

    // ----------------------------------------------------------------
    // 3. ELECTRICITY PRICE (1-Column Sliders + Floor Guard + Fast-Start DM)
    // ----------------------------------------------------------------
    let priceBody = collapsedHint();
    if (c.price.enabled) {
      const showArea = c.price.source !== "ha_sensor" && c.price.source !== "tibber_api";
      const showTibber = c.price.source === "tibber_api" || c.price.source === "auto";
      const pMode = c.price.pricing_mode || "trading";
      const showFixedThresholds = pMode === "fixed" || pMode === "hybrid";
      priceBody =
        `<div class="slider-stack">` +
        selectField("price.source", "lbl_price_source", c.price.source, [
          ["auto", "Auto (HA-sensor → Tibber API → Spotpris-API)"],
          ["ha_sensor", "Endast HA-prissensor (Nord Pool / Tibber)"],
          ["tibber_api", "Direkt Tibber API (Token)"],
          ["spot_api", "Inbyggt Spotpris-API (SE1–SE4)"],
        ]) +
        selectField("price.pricing_mode", "lbl_pricing_mode", pMode, [
          ["trading", t("opt_pmode_trading")],
          ["fixed", t("opt_pmode_fixed")],
          ["hybrid", t("opt_pmode_hybrid")],
        ]) +
        (showFixedThresholds
          ? `<div class="info-box-section" style="margin-top:0;">` +
            sliderField("price.fixed_very_cheap_sek", "lbl_fix_vcheap", c.price.fixed_very_cheap_sek ?? 0.30, 0.0, 2.5, 0.05, " kr") +
            sliderField("price.fixed_cheap_sek", "lbl_fix_cheap", c.price.fixed_cheap_sek ?? 0.70, 0.0, 3.5, 0.05, " kr") +
            sliderField("price.fixed_expensive_sek", "lbl_fix_exp", c.price.fixed_expensive_sek ?? 1.80, 0.5, 6.0, 0.05, " kr") +
            sliderField("price.fixed_very_expensive_sek", "lbl_fix_vexp", c.price.fixed_very_expensive_sek ?? 2.80, 1.0, 8.0, 0.1, " kr") +
            `</div>`
          : "") +
        (showTibber
          ? `<div class="field">
               <label>${escapeHtml(t("lbl_tibber_token"))}</label>
               <input type="password" autocomplete="off" placeholder="developer.tibber.com token..." data-cfg-str="price.tibber_api_token" value="${escapeHtml(c.price.tibber_api_token || "")}" />
             </div>`
          : "") +
        (showArea
          ? selectField("location.price_area", "lbl_price_area", c.location.price_area, [
              ["SE1", "SE1 (Luleå)"],
              ["SE2", "SE2 (Sundsvall)"],
              ["SE3", "SE3 (Stockholm)"],
              ["SE4", "SE4 (Malmö)"],
              ["NO1", "NO1"],
              ["DK1", "DK1"],
              ["FI", "FI"],
            ])
          : "") +
        sliderField("price.max_boost_offset", "lbl_max_boost", c.price.max_boost_offset, 0, 5, 0.5, " K", true, "desc_max_boost") +
        sliderField("price.max_cut_offset", "lbl_max_cut", c.price.max_cut_offset, 0, 5, 0.5, " K", false, "desc_max_cut") +
        sliderField("price.min_spread_sek", "lbl_min_spread", c.price.min_spread_sek, 0.05, 1.5, 0.05, " kr", false, "desc_min_spread") +
        `</div>` +
        subFeatureBox(
          "price.grid_tariff_enabled",
          "lbl_grid_tariff_en",
          c.price.grid_tariff_enabled,
          `<div class="slider-stack">` +
            sliderField("price.grid_high_fee_sek_kwh", "lbl_grid_high_fee", c.price.grid_high_fee_sek_kwh ?? 0.45, 0.05, 2.0, 0.05, " kr") +
            sliderField("price.grid_high_start_hour", "lbl_grid_high_start", c.price.grid_high_start_hour ?? 6, 0, 23, 1, ":00") +
            sliderField("price.grid_high_end_hour", "lbl_grid_high_end", c.price.grid_high_end_hour ?? 22, 1, 24, 1, ":00") +
            toggleField("price.grid_high_weekdays_only", "lbl_weekdays_only", c.price.grid_high_weekdays_only ?? true, false) +
            `</div>`,
          "desc_grid_tariff"
        ) +
        subFeatureBox(
          "price.peak_shaving_enabled",
          "lbl_peak_shaving_en",
          c.price.peak_shaving_enabled,
          `<div class="slider-stack">` +
            sliderField("price.peak_limit_kw", "lbl_peak_limit_kw", c.price.peak_limit_kw ?? 6.0, 2.0, 20.0, 0.5, " kW") +
            sliderField("price.peak_curve_drop_k", "lbl_peak_drop_k", c.price.peak_curve_drop_k ?? 2.0, 0.5, 5.0, 0.5, " K") +
            sliderField("price.peak_start_hour", "lbl_peak_start_h", c.price.peak_start_hour ?? 7, 0, 23, 1, ":00") +
            sliderField("price.peak_end_hour", "lbl_peak_end_h", c.price.peak_end_hour ?? 21, 1, 24, 1, ":00") +
            toggleField("price.peak_weekdays_only", "lbl_weekdays_only", c.price.peak_weekdays_only ?? false, false) +
            toggleField("price.peak_pause_hw", "lbl_peak_pause_hw", c.price.peak_pause_hw ?? true, false) +
            `</div>`,
          "desc_peak_shaving"
        ) +
        subFeatureBox(
          "price.min_indoor_guard_enabled",
          "lbl_price_indoor_guard",
          c.price.min_indoor_guard_enabled,
          sliderField("price.min_indoor_offset_c", "lbl_price_indoor_floor", c.price.min_indoor_offset_c ?? -0.5, -3.0, 1.0, 0.1, " °C", true),
          "desc_price_indoor_guard"
        ) +
        toggleField("price.fast_start_dm_enabled", "lbl_price_fast_start", c.price.fast_start_dm_enabled, false, "desc_price_fast_start") +
        toggleField("price.include_vat", "lbl_inc_vat", c.price.include_vat, false) +
        advSection(
          "price_adv",
          `<div class="slider-stack">` +
            sliderField("price.window_hours", "lbl_window_h", c.price.window_hours, 4, 24, 1, " h") +
            sliderField("price.window_hours_hw", "lbl_window_hw_h", c.price.window_hours_hw ?? 7, 2, 18, 1, " h") +
            sliderField("price.extra_fee_sek_kwh", "lbl_extra_fee", c.price.extra_fee_sek_kwh, 0, 2.0, 0.05, " kr") +
            `</div>`
        );
    }
    const solar = c.solar || {};
    const solarBox = subFeatureBox(
      "solar.enabled",
      "lbl_solar_surplus",
      Boolean(solar.enabled),
      `<div class="slider-stack">` +
        sliderField("solar.start_w", "lbl_solar_start_w", solar.start_w ?? 1000, 200, 8000, 100, " W") +
        sliderField("solar.release_w", "lbl_solar_release_w", solar.release_w ?? 300, 0, 4000, 50, " W") +
        sliderField("solar.hold_on_min", "lbl_solar_hold_on", solar.hold_on_min ?? 10, 5, 30, 1, " min") +
        sliderField("solar.hold_off_min", "lbl_solar_hold_off", solar.hold_off_min ?? 10, 5, 30, 1, " min") +
        sliderField("solar.boost_k", "lbl_solar_boost", solar.boost_k ?? 1, 0.5, 3, 0.5, " K", true) +
        toggleField("solar.charge_hotwater", "lbl_solar_hw", solar.charge_hotwater !== false, false) +
        `</div>`,
      "desc_solar_surplus"
    );
    document.getElementById("formPrice").innerHTML =
      toggleField("price.enabled", "sec_price_enable", c.price.enabled, true) + priceBody + solarBox;

    // ----------------------------------------------------------------
    // 4. GLOBAL SAFETY & AUXILIARY HEATER GUARD
    // ----------------------------------------------------------------
    document.getElementById("formSafety").innerHTML =
      `<div class="slider-stack">` +
      sliderField("safety.min_total_offset", "lbl_min_total_off", c.safety.min_total_offset, -10, 0, 0.5, " K") +
      sliderField("safety.max_total_offset", "lbl_max_total_off", c.safety.max_total_offset, 0, 10, 0.5, " K", true) +
      selectField("safety.offset_step", "lbl_offset_step", c.safety.offset_step, [
        ["1.0", "1.0 K (F-serien standard)"],
        ["0.5", "0.5 K (S-serien / finsteg)"],
      ]) +
      sliderField("safety.min_write_interval_min", "lbl_write_int", c.safety.min_write_interval_min, 1, 30, 1, " min") +
      sliderField("safety.max_offset_change_per_write", "lbl_max_step_write", c.safety.max_offset_change_per_write ?? 0, 0, 4, 0.5, " K") +
      `</div>` +
      toggleField("safety.external_controller_active", "lbl_ext_ctrl_active", Boolean(c.safety.external_controller_active), false, "desc_ext_ctrl_active") +
      subFeatureBox(
        "safety.heater_guard_enabled",
        "lbl_heater_guard_en",
        c.safety.heater_guard_enabled,
        numField("safety.heater_start_dm", "lbl_heater_start_dm", c.safety.heater_start_dm, "10") +
          sliderField("safety.heater_margin_dm", "lbl_heater_margin_dm", c.safety.heater_margin_dm, 20, 250, 10, " GM") +
          sliderField("safety.allow_heater_below_outdoor_c", "lbl_allow_heater_c", c.safety.allow_heater_below_outdoor_c, -25, 5, 1, " °C") +
          toggleField("safety.heater_guard_block_price_drop", "lbl_heater_block_drop", c.safety.heater_guard_block_price_drop !== false, false, "desc_heater_block_drop") +
          sliderField("safety.heater_guard_no_drop_below_c", "lbl_heater_no_drop_c", c.safety.heater_guard_no_drop_below_c ?? -5, -20, 5, 1, " °C"),
        "desc_heater_guard"
      );

    // ----------------------------------------------------------------
    // 5. DEDICATED SMART HOT WATER
    // ----------------------------------------------------------------
    const hwModeOptions = [
      ["blocked", t("hw_mode_blocked")],
      ["economy", t("hw_mode_economy")],
      ["normal", t("hw_mode_normal")],
      ["luxury", t("hw_mode_luxury")],
    ];

    let hwBody = collapsedHint();
    if (c.hotwater.enabled) {
      const showerGuardBox = subFeatureBox(
        "hotwater.auto_luxury_enabled",
        "lbl_auto_lux",
        c.hotwater.auto_luxury_enabled,
        sliderField("hotwater.shower_drop_c", "lbl_shower_drop", c.hotwater.shower_drop_c, 2, 15, 0.5, " °C") +
          sliderField("hotwater.shower_window_min", "lbl_shower_win", c.hotwater.shower_window_min, 3, 30, 1, " min") +
          sliderField("hotwater.emergency_lux_below_c", "lbl_emerg_lux", c.hotwater.emergency_lux_below_c, 30, 45, 1, " °C"),
        "desc_auto_lux"
      );

      if (hwStrategy === "vv_ai") {
        hwBody =
          `<div style="margin-bottom: 10px;">` +
          selectField("hotwater.strategy", "lbl_hw_strategy", hwStrategy, [
            ["vv_ai", t("opt_hw_vvai")],
            ["price_levels", t("opt_hw_price_levels")],
          ]) +
          `</div>` +
          toggleField("hotwater.vv_ai_learning_enabled", "lbl_vvai_learn_en", c.hotwater.vv_ai_learning_enabled, false, "desc_vvai_learn") +
          toggleField("hotwater.vv_ai_use_price", "lbl_vvai_use_price", c.hotwater.vv_ai_use_price, false, "desc_vvai_price") +
          `<div class="slider-stack">` +
          sliderField("hotwater.min_comfort_temp_c", "lbl_min_comfort", c.hotwater.min_comfort_temp_c ?? 42.0, 35, 50, 1, " °C", false, "desc_min_comfort") +
          sliderField("hotwater.stop_temp_eco_c", "lbl_stop_eco", c.hotwater.stop_temp_eco_c ?? 48.0, 40, 55, 1, " °C") +
          sliderField("hotwater.stop_temp_normal_c", "lbl_stop_norm", c.hotwater.stop_temp_normal_c ?? 52.0, 45, 58, 1, " °C") +
          sliderField("hotwater.stop_temp_lux_c", "lbl_stop_lux", c.hotwater.stop_temp_lux_c ?? 58.0, 50, 65, 1, " °C") +
          `</div>` +
          showerGuardBox +
          advSection(
            "hw_adv",
            `<div class="slider-stack" style="margin-bottom: 12px;">` +
              sliderField("hotwater.vv_ai_learning_rate", "lbl_vvai_rate", c.hotwater.vv_ai_learning_rate ?? 10, 1, 10, 1, " %", false, "desc_vvai_rate") +
              sliderField("hotwater.vv_ai_min_drop_c", "lbl_vvai_min_drop", c.hotwater.vv_ai_min_drop_c ?? 3.0, 1, 10, 0.5, " °C") +
              sliderField("hotwater.vv_ai_price_window_hours", "lbl_vvai_price_win", c.hotwater.vv_ai_price_window_hours ?? 7, 2, 16, 1, " h") +
              sliderField("hotwater.vv_ai_preheat_hours", "lbl_vvai_preheat", c.hotwater.vv_ai_preheat_hours ?? 2, 1, 6, 1, " h") +
              sliderField("hotwater.vv_ai_peak_threshold_c", "lbl_vvai_peak_thr", c.hotwater.vv_ai_peak_threshold_c ?? 3.0, 1, 10, 0.5, " °C") +
              `</div>` +
              `<button type="button" class="btn" id="btnResetVvAi">${escapeHtml(t("btn_reset_vvai"))}</button>`
          );
      } else {
        hwBody =
          `<div style="margin-bottom: 10px;">` +
          selectField("hotwater.strategy", "lbl_hw_strategy", hwStrategy, [
            ["vv_ai", t("opt_hw_vvai")],
            ["price_levels", t("opt_hw_price_levels")],
          ]) +
          `</div>` +
          `<div class="form-grid" style="margin-bottom: 10px;">` +
          selectField("hotwater.hw_mode_very_cheap", "lbl_hw_lvl_vcheap", c.hotwater.hw_mode_very_cheap || "luxury", hwModeOptions) +
          selectField("hotwater.hw_mode_cheap", "lbl_hw_lvl_cheap", c.hotwater.hw_mode_cheap || "normal", hwModeOptions) +
          selectField("hotwater.hw_mode_normal", "lbl_hw_lvl_normal", c.hotwater.hw_mode_normal || "normal", hwModeOptions) +
          selectField("hotwater.hw_mode_expensive", "lbl_hw_lvl_exp", c.hotwater.hw_mode_expensive || "economy", hwModeOptions) +
          selectField("hotwater.hw_mode_very_expensive", "lbl_hw_lvl_vexp", c.hotwater.hw_mode_very_expensive || "blocked", hwModeOptions) +
          `</div>` +
          `<div class="slider-stack">` +
          sliderField("hotwater.min_comfort_temp_c", "lbl_min_comfort", c.hotwater.min_comfort_temp_c ?? 42.0, 35, 50, 1, " °C", false, "desc_min_comfort") +
          `</div>` +
          showerGuardBox;
      }
    }
    document.getElementById("formHotwater").innerHTML =
      toggleField("hotwater.enabled", "sec_hw_enable", c.hotwater.enabled, true) + hwBody;

    const resetBtn = document.getElementById("btnResetVvAi");
    if (resetBtn) {
      resetBtn.addEventListener("click", async () => {
        const res = await api("vv_ai/reset", "POST");
        state.evaluation = res.evaluation || state.evaluation;
        state.logs = res.logs || state.logs;
        if (NP.renderLiveViews) NP.renderLiveViews();
        showToast(t("vvai_reset_toast"));
      });
    }

    // ----------------------------------------------------------------
    // 6. VENTILATION / FAN
    // ----------------------------------------------------------------
    let fanBody = collapsedHint();
    if (c.fan.enabled) {
      fanBody =
        subFeatureBox(
          "fan.co2_enabled",
          "lbl_co2_en",
          c.fan.co2_enabled,
          sliderField("fan.co2_med_ppm", "lbl_co2_med", c.fan.co2_med_ppm, 500, 1400, 25, " ppm") +
            sliderField("fan.co2_high_ppm", "lbl_co2_high", c.fan.co2_high_ppm, 700, 2000, 25, " ppm")
        ) +
        subFeatureBox(
          "fan.humidity_enabled",
          "lbl_hum_en",
          c.fan.humidity_enabled,
          sliderField("fan.humidity_high_rh", "lbl_hum_high", c.fan.humidity_high_rh, 45, 90, 1, " %") +
            sliderField("fan.humidity_spike_rh", "lbl_hum_spike", c.fan.humidity_spike_rh, 2, 20, 1, " %") +
            sliderField("fan.humidity_hold_min", "lbl_hum_hold", c.fan.humidity_hold_min, 5, 60, 5, " min")
        ) +
        (cprType === "inverter"
          ? subFeatureBox(
              "fan.low_cpr_enabled",
              "lbl_low_cpr_en",
              c.fan.low_cpr_enabled,
              sliderField("fan.low_cpr_freq_hz", "lbl_low_cpr_hz", c.fan.low_cpr_freq_hz, 20, 60, 1, " Hz") +
                sliderField("fan.cold_outdoor_limit_c", "lbl_cold_out_c", c.fan.cold_outdoor_limit_c, -20, 5, 1, " °C")
            )
          : "");
    }
    document.getElementById("formFan").innerHTML =
      toggleField("fan.enabled", "sec_fan_enable", c.fan.enabled, true) + fanBody;

    // ----------------------------------------------------------------
    // 7. SYSTEM PROFILE + OPTIONAL VIRTUAL RMU-40
    // ----------------------------------------------------------------
    const hp = c.house_profile || {};
    const hpEl = document.getElementById("formHouseProfile");
    if (hpEl) {
      hpEl.innerHTML =
        `<div class="form-grid">` +
        selectField("house_profile.energy_class", "lbl_hp_energy_class", hp.energy_class || "B", [
          ["A", "Energiklass A (< 45 kWh/m²/år)"],
          ["B", "Energiklass B (40–70 kWh/m²/år)"],
          ["C", "Energiklass C (65–95 kWh/m²/år)"],
          ["D", "Energiklass D (90–125 kWh/m²/år)"],
          ["E", "Energiklass E (120–155 kWh/m²/år)"],
          ["F", "Energiklass F (150–190 kWh/m²/år)"],
          ["G", "Energiklass G (> 185 kWh/m²/år)"],
          ["unknown", "Vet ej / Uppskatta"],
        ]) +
        selectField("house_profile.thermal_mass", "lbl_hp_thermal_mass", hp.thermal_mass || "normal", [
          ["heavy", "Tung stomme (tegel / betong / timmer)"],
          ["normal", "Normal stomme (standard trähus)"],
          ["light", "Lätt stomme (snabb temperaturrespons)"],
        ]) +
        selectField("house_profile.floors", "lbl_hp_floors", String(hp.floors || "2"), [
          ["1", "1-plan"],
          ["1.5", "1,5-plan"],
          ["2", "2-plan"],
          ["3", "2-plan + källare (3 nivåer)"],
        ]) +
        selectField("house_profile.emitter_sizing", "lbl_hp_emitter_sizing", hp.emitter_sizing || "modern_rad", [
          ["floor", "Golvvärme (lågtemperatur)"],
          ["combo", "Kombination (golv + radiatorer)"],
          ["modern_rad", "Moderna / större radiatorer"],
          ["older_rad", "Äldre / mindre radiatorer"],
        ]) +
        `</div><div class="slider-stack" style="margin-top: 12px;">` +
        sliderField("house_profile.heated_area_m2", "lbl_hp_area", hp.heated_area_m2 ?? 150, 40, 400, 10, " m²") +
        sliderField("house_profile.compressor_kw", "lbl_hp_cpr_kw", hp.compressor_kw ?? 1.8, 0.8, 6.0, 0.1, " kW") +
        `</div>`;
    }

    const connType = prof.connection_type || "nibegw";
    const myUplinkHint =
      connType === "myuplink"
        ? `<div class="helper-note" style="margin-top: 10px;">☁️ ${escapeHtml(t("myuplink_info_note"))}</div>`
        : "";

    document.getElementById("formProfile").innerHTML =
      (ptype === "ground" ? toggleField("pump_profile.has_flm", "lbl_has_flm", prof.has_flm) : "") +
      `<div class="form-grid">` +
      selectField("pump_profile.connection_type", "lbl_conn_type", connType, [
        ["nibegw", t("opt_conn_nibegw")],
        ["myuplink", t("opt_conn_myuplink")],
        ["auto", t("opt_conn_auto")],
      ]) +
      selectField("pump_profile.pump_type", "lbl_pump_type", ptype, [
        ["ground", t("opt_ground")],
        ["exhaust", t("opt_exhaust")],
        ["air_water", t("opt_air_water")],
      ]) +
      selectField("pump_profile.compressor_type", "lbl_cpr_type", cprType, [
        ["on_off", t("opt_cpr_onoff")],
        ["inverter", t("opt_cpr_inv")],
      ]) +
      selectField("pump_profile.emitter_type", "lbl_emitter_type", prof.emitter_type || "radiators", [
        ["radiators", t("opt_emit_rad")],
        ["floor", t("opt_emit_floor")],
        ["combo", t("opt_emit_combo")],
      ]) +
      `<div class="field"><label>${escapeHtml(t("lbl_model_name"))}</label><input type="text" data-cfg-str="pump_profile.model_name" value="${escapeHtml(prof.model_name || "")}" /></div>` +
      (ptype === "ground"
        ? selectField("pump_profile.boreholes", "lbl_boreholes", Math.max(1, Math.min(2, Number(prof.boreholes || 1))), [
            [1, "1"],
            [2, "2"],
          ])
        : "") +
      selectField("pump_profile.climate_systems", "lbl_clim_sys", systemsCount, [
        ["1", "1 (S1)"],
        ["2", "2 (S1 + S2)"],
        ["3", "3 (S1–S3)"],
        ["4", "4 (S1–S4)"],
      ]) +
      numField("location.latitude", "lbl_lat", c.location.latitude, "0.0001") +
      numField("location.longitude", "lbl_lon", c.location.longitude, "0.0001") +
      `</div>` +
      myUplinkHint;

    const rmu = c.rmu40 || {};
    const rmuEl = document.getElementById("formRmu40");
    if (rmuEl) {
      let rmuBody = collapsedHint();
      if (rmu.enabled) {
        const isUdp = rmu.mode === "nibegw_udp";
        let rmuToggles = "";
        let rmuPorts = "";
        for (let z = 1; z <= systemsCount; z++) {
          rmuToggles += toggleField(`rmu40.s${z}_enabled`, `lbl_rmu_s${z}`, Boolean(rmu[`s${z}_enabled`]));
          rmuPorts += numField(`rmu40.udp_port_s${z}`, `lbl_rmu_port_s${z}`, rmu[`udp_port_s${z}`] ?? (9998 + z), "1");
        }
        rmuBody =
          `<div class="slider-stack">` +
          selectField("rmu40.mode", "lbl_rmu_mode", rmu.mode || "ha_register", [
            ["ha_register", t("opt_rmu_ha")],
            ["nibegw_udp", t("opt_rmu_udp")],
          ]) +
          `</div>` +
          rmuToggles +
          (isUdp
            ? `<div class="form-grid" style="margin-bottom: 10px;">
                 <div class="field"><label>${escapeHtml(t("lbl_rmu_host"))}</label><input type="text" data-cfg-str="rmu40.nibegw_host" value="${escapeHtml(rmu.nibegw_host || "")}" placeholder="192.168.1.50" /></div>
                 ${rmuPorts}
               </div>`
            : "") +
          `<div class="slider-stack">` +
          sliderField("rmu40.sensor_timeout_min", "lbl_rmu_timeout", rmu.sensor_timeout_min ?? 30, 5, 120, 5, " min") +
          `</div>`;
      }
      rmuEl.innerHTML =
        toggleField("rmu40.enabled", "lbl_rmu_enable", Boolean(rmu.enabled), true, "desc_rmu_enable") + rmuBody;
    }

    // ----------------------------------------------------------------
    // 8. CATEGORIZED ENTITY MAPPING WITH LIVE STATUS PILLS
    // ----------------------------------------------------------------
    NP.renderEntitiesListOnly();

    // Track <details> open/close state across dynamic re-renders
    document.querySelectorAll("details.adv-disclosure[data-adv-id]").forEach((det) => {
      det.addEventListener("toggle", () => {
        state.openAdvSections[det.dataset.advId] = det.open;
      });
    });
  };

  function setDeep(obj, dottedPath, val) {
    const parts = dottedPath.split(".");
    let cur = obj;
    for (let i = 0; i < parts.length - 1; i++) {
      cur[parts[i]] = cur[parts[i]] || {};
      cur = cur[parts[i]];
    }
    cur[parts[parts.length - 1]] = val;
  }

  NP.setDeep = setDeep;

  NP.collectPatchFromDom = function collectPatchFromDom() {
    const patch = {};
    document.querySelectorAll("[data-cfg-bool]").forEach((el) => {
      setDeep(patch, el.dataset.cfgBool, el.checked);
    });
    document.querySelectorAll("[data-cfg-num]").forEach((el) => {
      setDeep(patch, el.dataset.cfgNum, Number(el.value));
    });
    document.querySelectorAll("[data-cfg-str]").forEach((el) => {
      const v = el.value.trim();
      if (el.dataset.cfgStr === "safety.offset_step" || el.dataset.cfgStr === "pump_profile.climate_systems" || el.dataset.cfgStr === "pump_profile.boreholes") {
        setDeep(patch, el.dataset.cfgStr, Number(v));
      } else {
        setDeep(patch, el.dataset.cfgStr, v);
      }
    });
    return patch;
  };

  function mergeIntoLocalConfig(target, src) {
    Object.entries(src || {}).forEach(([k, v]) => {
      if (v && typeof v === "object" && !Array.isArray(v) && typeof target[k] === "object") {
        mergeIntoLocalConfig(target[k], v);
      } else {
        target[k] = v;
      }
    });
  }

  NP.syncDraftToStateConfig = function syncDraftToStateConfig() {
    if (!NP.state.config) return;
    NP.markDirty(true);
    mergeIntoLocalConfig(NP.state.config, NP.collectPatchFromDom());
  };

  NP.renderWizardQuickEntities = function renderWizardQuickEntities() {
    const { state, escapeHtml } = NP;
    const ents = (state.config && state.config.entities) || {};
    const quickKeys = [
      ["curve_offset_s1", "Kurvjustering S1 (47011)"],
      ["indoor_temp_s1", "Inomhusgivare S1 (sensor.*)"],
      ["supply_pump_speed", "GP1 Pumphastighet % (43437)"],
      ["price_sensor", "Elprissensor (valfri)"],
    ];
    document.getElementById("wizQuickEntities").innerHTML = quickKeys
      .map(
        ([k, lbl]) => `
        <div class="field">
          <label>${escapeHtml(lbl)}</label>
          <input type="text" list="haEntitiesDatalist" data-wiz-ent="${escapeHtml(k)}" value="${escapeHtml(ents[k] || "")}" placeholder="Auto / entity_id" />
        </div>`
      )
      .join("");
  };
})();
