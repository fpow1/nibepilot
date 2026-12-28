/* NibePilot Progressive-Disclosure Forms & Categorized Entity Mapper */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  const SKIP_DEFAULT_PREFIXES = ["pump_profile.", "pump_settings.", "entities.", "location."];

  function getDefaultForPath(path) {
    if (!path || typeof path !== "string") return undefined;
    if (SKIP_DEFAULT_PREFIXES.some((pfx) => path.startsWith(pfx))) return undefined;
    const defs = NP.state && NP.state.configDefaults;
    if (!defs || typeof defs !== "object") return undefined;
    const parts = path.split(".");
    let cur = defs;
    for (let i = 0; i < parts.length; i++) {
      if (cur === null || cur === undefined || typeof cur !== "object") return undefined;
      if (!Object.prototype.hasOwnProperty.call(cur, parts[i])) return undefined;
      cur = cur[parts[i]];
    }
    return cur;
  }

  NP.getDefaultForPath = getDefaultForPath;

  function isSameAsDefault(val, defVal, kind) {
    if (kind === "bool") return Boolean(val) === Boolean(defVal);
    if (kind === "num") {
      const n = Number(val);
      const d = Number(defVal);
      return Number.isFinite(n) && Number.isFinite(d) && Math.abs(n - d) <= 1e-6;
    }
    if (String(val ?? "") === String(defVal ?? "")) return true;
    const sVal = String(val ?? "").trim();
    const sDef = String(defVal ?? "").trim();
    if (sVal !== "" && sDef !== "") {
      const n = Number(sVal);
      const d = Number(sDef);
      if (Number.isFinite(n) && Number.isFinite(d)) return Math.abs(n - d) <= 1e-6;
    }
    return false;
  }

  function renderDefaultHint(path, isDiff, dispText) {
    const { t, escapeHtml } = NP;
    return `
      <div class="field-default-row${isDiff ? "" : " hidden"}" data-default-row="${escapeHtml(path)}">
        <span class="field-default-text">${escapeHtml(t("lbl_default_prefix"))} ${escapeHtml(dispText)}</span>
        <button type="button" class="field-reset-btn" data-reset-field="${escapeHtml(path)}">${escapeHtml(t("btn_reset_field"))}</button>
      </div>`;
  }

  NP.refreshFieldDefaultRow = function refreshFieldDefaultRow(el) {
    if (!el || !el.dataset) return;
    const path = el.dataset.cfgNum || el.dataset.cfgStr || el.dataset.cfgBool;
    const defVal = getDefaultForPath(path);
    if (defVal === undefined) return;
    const box = el.closest(".slider-field, .field, .toggle-row");
    const row = box && box.querySelector(`[data-default-row="${path}"]`);
    if (!row) return;
    let same = true;
    if (el.dataset.cfgBool) {
      same = isSameAsDefault(el.checked, defVal, "bool");
    } else if (el.dataset.cfgNum) {
      same = isSameAsDefault(el.value, defVal, "num");
    } else {
      same = isSameAsDefault(el.value, defVal, "str");
    }
    row.classList.toggle("hidden", same);
  };

  function renderRecInline(rec, unknownLabel = "") {
    const { escapeHtml } = NP;
    if (!rec) return "";
    const tone = rec.cls || "neutral";
    const badgeText = rec.badge || unknownLabel;
    if (!badgeText && !rec.sub) return "";
    return `
      <div class="rec-inline">
        ${badgeText ? `<span class="rec-pill rec-pill-${escapeHtml(tone)}">${escapeHtml(badgeText)}</span>` : ""}
        ${rec.sub ? `<span class="rec-sub">${escapeHtml(rec.sub)}</span>` : ""}
      </div>`;
  }

  NP.isAwayModeActive = function isAwayModeActive() {
    const st = NP.state || {};
    const qm = (st.config && st.config.quick_modes) || {};
    const awayEval = (st.evaluation && st.evaluation.away) || {};
    return awayEval.phase
      ? Boolean(awayEval.active)
      : (Boolean(qm.away_mode_enabled) || Boolean(st.telemetry && st.telemetry.away_mode));
  };

  NP.hasUnsavedAwayBoxEdits = function hasUnsavedAwayBoxEdits() {
    const st = NP.state || {};
    if (!st.hasUnsavedFormEdits || !st.savedConfigSnapshot) return false;
    const saved = st.savedConfigSnapshot;
    const cur = st.config || {};
    const box = document.getElementById("formQuickModes");
    const readVal = (attr, path, fallback) => {
      if (box) {
        const el = box.querySelector(`[data-cfg-${attr}="${path}"]`);
        if (el) return attr === "bool" ? Boolean(el.checked) : el.value;
      }
      const parts = path.split(".");
      let node = cur;
      for (let i = 0; i < parts.length; i++) {
        if (!node || typeof node !== "object") return fallback;
        node = node[parts[i]];
      }
      return node === undefined ? fallback : node;
    };
    const savedQm = saved.quick_modes || {};
    const savedInd = saved.indoor || {};
    if (String(readVal("str", "quick_modes.away_return_at", "") || "").trim() !== String(savedQm.away_return_at || "").trim()) {
      return true;
    }
    if (Boolean(readVal("bool", "quick_modes.away_preheat_enabled", true)) !== (savedQm.away_preheat_enabled !== false)) {
      return true;
    }
    if (String(readVal("str", "quick_modes.away_hw_mode", "economy") || "economy").trim() !== String(savedQm.away_hw_mode || "economy").trim()) {
      return true;
    }
    const curDropK = Number(readVal("num", "quick_modes.away_curve_drop_k", 2.0));
    const savedDropK = Number(savedQm.away_curve_drop_k ?? 2.0);
    if (Number.isFinite(curDropK) && Number.isFinite(savedDropK) && Math.abs(curDropK - savedDropK) > 1e-6) {
      return true;
    }
    const curDropC = Number(readVal("num", "indoor.away_drop_c", 2.0));
    const savedDropC = Number(savedInd.away_drop_c ?? 2.0);
    if (Number.isFinite(curDropC) && Number.isFinite(savedDropC) && Math.abs(curDropC - savedDropC) > 1e-6) {
      return true;
    }
    return false;
  };

  NP.renderMyuplinkSmartPriceRec = function renderMyuplinkSmartPriceRec() {
    const { state, t, escapeHtml } = NP;
    const host = document.getElementById("muSmartPriceRec");
    if (!host) return;
    const prof = (state.config && state.config.pump_profile) || {};
    const show = prof.connection_type === "myuplink" && Boolean(prof.myuplink_control_beta);
    if (!show) {
      host.innerHTML = "";
      host.style.display = "none";
      return;
    }
    const spRaw = state.writeSafety ? state.writeSafety.smart_price_adaption : null;
    const spVal = typeof spRaw === "boolean" ? spRaw : null;
    const spRec = NP.getRecommendation("myuplink_smart_price", spVal, state.lang);
    host.style.display = "";
    host.innerHTML =
      `<div class="mu-smart-price-row">` +
      `<span class="mu-smart-price-lbl">${escapeHtml(t("lbl_myuplink_smart_price"))}</span>` +
      `${renderRecInline(spRec, t("lbl_status_unknown"))}` +
      `</div>`;
  };

  function toggleField(path, labelKey, val, isMaster = false, descKey = "", recKey = "") {
    const { t, escapeHtml } = NP;
    const defVal = getDefaultForPath(path);
    let defHtml = "";
    if (defVal !== undefined) {
      const isDiff = !isSameAsDefault(Boolean(val), defVal, "bool");
      const disp = defVal ? t("val_on") : t("val_off");
      defHtml = renderDefaultHint(path, isDiff, disp);
    }
    const recHtml = recKey
      ? renderRecInline(NP.getRecommendation(recKey, Boolean(val), NP.state.lang))
      : "";
    return `
      <div class="toggle-row ${isMaster ? "master-toggle" : ""}">
        <div class="toggle-label-stack">
          <span class="toggle-label-wrap">
            <span>${escapeHtml(t(labelKey))}</span>
            <button type="button" class="help-badge" data-help-key="${escapeHtml(path)}" title="?">?</button>
          </span>
          ${descKey ? `<div class="field-desc">${escapeHtml(t(descKey))}</div>` : ""}
          ${recHtml}
          ${defHtml}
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

  // v1.9.44: floor (blocks price cuts) and ceiling (blocks price boosts)
  // shown as one pair right under max boost/cut, each with its own switch.
  function indoorLimitsBox(c) {
    const { t, escapeHtml } = NP;
    const floorOn = Boolean(c.price.min_indoor_guard_enabled);
    const ceilOn = c.price.max_indoor_guard_enabled ?? true;
    return `
      <div class="sub-feature-box indoor-limits-box">
        <div class="sub-feature-title">${escapeHtml(t("lbl_price_indoor_limits"))}</div>
        <div class="field-desc">${escapeHtml(t("desc_price_indoor_limits"))}</div>
        <div class="sub-feature-body">
          ${toggleField("price.max_indoor_guard_enabled", "lbl_price_indoor_ceiling_guard", ceilOn, false)}
          ${ceilOn ? `<div class="slider-stack">${sliderField("price.max_indoor_offset_c", "lbl_price_indoor_ceiling", c.price.max_indoor_offset_c ?? 0.5, 0.1, 3.0, 0.1, " °C", true)}</div>` : ""}
          ${toggleField("price.min_indoor_guard_enabled", "lbl_price_indoor_guard", floorOn, false)}
          ${floorOn ? `<div class="slider-stack">${sliderField("price.min_indoor_offset_c", "lbl_price_indoor_floor", c.price.min_indoor_offset_c ?? -0.5, -3.0, 1.0, 0.1, " °C", true)}</div>` : ""}
        </div>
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

  // P2-17: numeric fields carry their backend range as min/max so the
  // browser clamps before anything is sent; collectPatchFromDom also
  // drops empty / non-numeric values instead of turning them into 0/NaN.
  function numField(path, labelKey, val, step = "0.1", min = null, max = null) {
    const { t, escapeHtml } = NP;
    const minAttr = min !== null && min !== undefined ? ` min="${escapeHtml(min)}"` : "";
    const maxAttr = max !== null && max !== undefined ? ` max="${escapeHtml(max)}"` : "";
    const defVal = getDefaultForPath(path);
    const defHtml =
      defVal !== undefined
        ? renderDefaultHint(path, !isSameAsDefault(val ?? 0, defVal, "num"), String(defVal))
        : "";
    return `
      <div class="field">
        <label>${escapeHtml(t(labelKey))}</label>
        <input type="number" step="${escapeHtml(step)}"${minAttr}${maxAttr} data-cfg-num="${escapeHtml(path)}" value="${escapeHtml(val ?? 0)}" />
        ${defHtml}
      </div>`;
  }

  function sliderField(path, labelKey, val, min, max, step, unit = "", plusSign = false, descKey = "") {
    const { t, escapeHtml } = NP;
    const nVal = Number(val ?? min);
    const digits = Number(step) < 0.1 ? 2 : Number(step) < 1 ? 1 : 0;
    const pct = Math.max(0, Math.min(100, ((nVal - min) / Math.max(1e-6, max - min)) * 100));
    const sign = plusSign && nVal > 0 ? "+" : "";
    const disp = `${sign}${nVal.toFixed(digits)}${unit}`;
    const defVal = getDefaultForPath(path);
    let defHtml = "";
    if (defVal !== undefined) {
      const dNum = Number(defVal);
      const dSign = plusSign && dNum > 0 ? "+" : "";
      const dDisp = `${dSign}${dNum.toFixed(digits)}${unit}`;
      defHtml = renderDefaultHint(path, !isSameAsDefault(nVal, dNum, "num"), dDisp);
    }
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
        ${defHtml}
      </div>`;
  }

  // v1.9.42 (#2): min/max total offset are relative to base offset S1.
  // Show the absolute range the pump actually gets, so -4 with base -2 is
  // not read as "never below -4".
  function totalOffsetRangeText(base, minRel, maxRel) {
    const lo = Math.max(-10, base + minRel);
    const hi = Math.min(10, base + maxRel);
    const fmt = (v) => `${v > 0 ? "+" : ""}${v.toFixed(1)}`;
    return NP.t("desc_total_off_range")
      .replace("{base}", fmt(base))
      .replace("{min}", fmt(lo))
      .replace("{max}", fmt(hi));
  }

  function totalOffsetRange(c) {
    const { escapeHtml } = NP;
    const base = Number((c.pump_settings || {}).base_offset_s1 || 0);
    const txt = totalOffsetRangeText(base, Number(c.safety.min_total_offset ?? -4), Number(c.safety.max_total_offset ?? 4));
    return `<div class="field-desc" id="totalOffsetRange" data-base="${base}">${escapeHtml(txt)}</div>`;
  }

  // Live update while the min/max sliders are dragged (called from app.js).
  NP.refreshTotalOffsetRange = function () {
    const box = document.getElementById("totalOffsetRange");
    if (!box) return;
    const num = (path, dflt) => {
      const el = document.querySelector(`[data-cfg-num="${path}"]`);
      const v = el ? Number(el.value) : NaN;
      return Number.isFinite(v) ? v : dflt;
    };
    box.textContent = totalOffsetRangeText(
      Number(box.dataset.base || 0),
      num("safety.min_total_offset", -4),
      num("safety.max_total_offset", 4)
    );
  };

  function selectField(path, labelKey, val, options, descKey = "") {
    const { t, escapeHtml } = NP;
    const optsHtml = options
      .map(
        ([ov, ol]) =>
          `<option value="${escapeHtml(ov)}" ${String(val) === String(ov) ? "selected" : ""}>${escapeHtml(ol)}</option>`
      )
      .join("");
    const labelHtml = descKey
      ? `<span class="toggle-label-wrap"><label>${escapeHtml(t(labelKey))}</label><button type="button" class="help-badge" data-help-key="${escapeHtml(path)}" title="?">?</button></span>`
      : `<label>${escapeHtml(t(labelKey))}</label>`;
    const defVal = getDefaultForPath(path);
    let defHtml = "";
    if (defVal !== undefined) {
      const matchOpt = options.find(([ov]) => isSameAsDefault(ov, defVal, "str"));
      const disp = matchOpt ? String(matchOpt[1]) : String(defVal);
      defHtml = renderDefaultHint(path, !isSameAsDefault(val, defVal, "str"), disp);
    }
    return `
      <div class="field">
        ${labelHtml}
        ${descKey ? `<div class="field-desc">${escapeHtml(t(descKey))}</div>` : ""}
        <select data-cfg-str="${escapeHtml(path)}">${optsHtml}</select>
        ${defHtml}
      </div>`;
  }

  function collapsedHint() {
    const { t, escapeHtml } = NP;
    return `<div class="collapsed-hint">${escapeHtml(t("status_off_collapsed"))}</div>`;
  }

  NP.buildModelSelectOptionsHtml = function buildModelSelectOptionsHtml(selectedId) {
    const { state, t, escapeHtml } = NP;
    const models = (state.pumpModels && state.pumpModels.models) || [];
    const curId = String(selectedId || "f1245").trim().toLowerCase();
    const groups = [
      ["ground_f", t("grp_ground_f")],
      ["ground_s", t("grp_ground_s")],
      ["exhaust", t("grp_exhaust")],
      ["air_water", t("grp_air_water")],
      ["custom", t("grp_other")],
    ];
    if (!models.length) {
      return `<option value="${escapeHtml(curId)}" selected>${escapeHtml(curId)}</option>`;
    }
    return groups
      .map(([gKey, gLabel]) => {
        const items = models.filter((m) => m.group === gKey);
        if (!items.length) return "";
        const opts = items
          .map(
            (m) =>
              `<option value="${escapeHtml(m.id)}" ${m.id === curId ? "selected" : ""}>${escapeHtml(m.name)}</option>`
          )
          .join("");
        return `<optgroup label="${escapeHtml(gLabel)}">${opts}</optgroup>`;
      })
      .join("");
  };

  NP.applyPumpModelPreset = function applyPumpModelPreset(modelId, cfgObj) {
    if (!cfgObj) return;
    cfgObj.pump_profile = cfgObj.pump_profile || {};
    const prof = cfgObj.pump_profile;
    const mid = String(modelId || "custom").trim().toLowerCase();
    prof.model_id = mid;
    const spec = NP.getPumpModelSpec(mid);
    if (spec && spec.id !== "custom") {
      prof.model_name = spec.name;
      prof.pump_series = spec.series || "auto";
      prof.pump_type = spec.pump_type || "ground";
      prof.compressor_type = spec.compressor_type || "inverter";
      if (prof.pump_type !== "ground") {
        prof.has_flm = false;
        prof.boreholes = 1;
      }
      cfgObj.house_profile = cfgObj.house_profile || {};
      if (spec.typical_compressor_kw) {
        cfgObj.house_profile.compressor_kw = spec.typical_compressor_kw;
      }
      if (spec.series === "f_series" && prof.connection_type === "modbus_tcp") {
        prof.connection_type = "nibegw";
      } else if (spec.series === "s_series" && prof.connection_type === "nibegw") {
        prof.connection_type = "modbus_tcp";
      }
    } else if (!["f_series", "s_series", "auto"].includes(prof.pump_series)) {
      prof.pump_series = "auto";
    }
  };

  // v1.9.13: getEntityDefs returns ALL definitions (4th element = show);
  // getActiveEntityDefs keeps the old filtered behaviour. The banner for
  // inactive entities needs labels for gated-off fields too, so it looks
  // them up here instead of duplicating the label strings.
  NP.getEntityDefs = function getEntityDefs() {
    const c = NP.state.config;
    if (!c) return [];
    const { t } = NP;
    const prof = c.pump_profile || {};
    const spec = NP.getPumpModelSpec(prof.model_id);
    const effSeries = NP.getEffectivePumpSeries(prof);
    const connType = prof.connection_type || "nibegw";
    const ptype = prof.pump_type || "ground";
    const cprType = prof.compressor_type || "on_off";
    const systemsCount = Math.max(1, Math.min(4, Number(prof.climate_systems || 1)));
    const boreholes = Math.max(1, Math.min(2, Number(prof.boreholes || 1)));
    const hasVent = ptype === "exhaust" || (ptype === "ground" && prof.has_flm);
    const hwStrategy = c.hotwater.strategy || "vv_ai";
    const extHwNote = spec && spec.integrated_hw === false ? t("lbl_ext_hw_opt") : "";
    // v1.9.11: prerequisite note for gated fields (Swedish/English, same
    // style as the other inline labels), and whether a field already has
    // a stored mapping -- a gated field with a stored mapping is still
    // shown so the mapping can be cleared in the UI instead of surviving
    // hidden behind "clear all".
    const req = (sv, en) => (NP.state.lang === "en" ? en : sv);
    const mapped = (k) => Boolean((c.entities && c.entities[k] || "").trim());

    // 1.9.22: English base labels; Swedish stays the default.
    const ENT_LABEL_EN = {
      "outdoor_temp": "BT1 Outdoor temperature",
      "supply_temp_s1": "BT2 Supply S1",
      "return_temp": "BT3 Return",
      "calc_supply_s1": "Calculated supply S1",
      "supply_temp_s2": "BT2 Supply S2",
      "calc_supply_s2": "Calculated supply S2",
      "supply_temp_s3": "BT2 Supply S3",
      "calc_supply_s3": "Calculated supply S3",
      "supply_temp_s4": "BT2 Supply S4",
      "calc_supply_s4": "Calculated supply S4",
      "exhaust_temp": "BT20 Exhaust air",
      "extract_temp": "BT21 Extract air",
      "curve_offset_s1": "Curve offset S1",
      "curve_offset_s2": "Curve offset S2",
      "curve_offset_s3": "Curve offset S3",
      "curve_offset_s4": "Curve offset S4",
      "heat_curve_write_s1": "Heating curve S1",
      "heat_curve_write_s2": "Heating curve S2",
      "heat_curve_write_s3": "Heating curve S3",
      "heat_curve_write_s4": "Heating curve S4",
      "stop_heating_write": "Stop heating / summer limit",
      "stop_additive_write": "Stop additional heat",
      "min_supply_s1_write": "Min supply S1",
      "compressor_starts_total": "Compressor starts (total)",
      "compressor_hours_total": "Compressor run time (h)",
      "compressor_hours_hw": "Hot-water run time (h)",
      "hot_gas_temp": "BT14 Hot gas",
      "suction_gas_temp": "BT17 Suction gas",
      "condenser_out_temp": "BT12 Condenser out",
      "max_supply_s1_write": "Max supply S1",
      "allow_heating_switch": "Allow heating",
      "pump_operating_mode": "Pump operating mode (Auto/Manual)",
      "degree_minutes_write": "Degree minutes (writable)",
      "fan_speed_mode": "Fan speed (select)",
      "degree_minutes": "Degree minutes (sensor)",
      "dm_start_heating": "Compressor start DM",
      "dm_diff_start_additive": "Aux heater start diff DM",
      "supply_pump_speed": "GP1 heating medium pump %",
      "brine_pump_speed": "GP2 brine pump %",
      "compressor_state": "Compressor on/off EP14",
      "compressor_freq": "Compressor frequency Hz",
      "heater_power": "Additional heat / immersion heater kW",
      "priority_mode": "Priority / reversing valve",
      "alarm_number": "Alarm status",
      "alarm_class1": "Class 1 alarm (S-series, 32196)",
      "defrosting": "Defrosting EB100-EP14 (S-series, 31820)",
      "room_sensor_use_s1": "Nibe room sensor control S1",
      "room_sensor_factor_s1": "Nibe room sensor factor S1",
      "room_sensor_use_s2": "Nibe room sensor control S2",
      "room_sensor_factor_s2": "Nibe room sensor factor S2",
      "room_sensor_use_s3": "Nibe room sensor control S3",
      "room_sensor_factor_s3": "Nibe room sensor factor S3",
      "room_sensor_use_s4": "Nibe room sensor control S4",
      "room_sensor_factor_s4": "Nibe room sensor factor S4",
      "hotwater_top": "BT7 Hot water top",
      "hotwater_charging": "BT6 Hot water charging",
      "hotwater_demand_mode": "Hot water mode (select)",
      "hotwater_temp_lux": "Temporary lux / more hot water",
      "hotwater_period": "HW period time / block",
      "hw_stop_eco": "HW stop temp economy",
      "hw_stop_normal": "HW stop temp normal",
      "hw_stop_lux": "HW stop temp luxury"
    };
    function withHint(key, baseLabel, extraNote = "") {
      if (NP.state.lang === "en" && ENT_LABEL_EN[key]) baseLabel = ENT_LABEL_EN[key];
      const hint = NP.getRegisterHint(key, effSeries, connType, prof.model_id);
      const parts = [hint, extraNote].filter(Boolean);
      return parts.length ? `${baseLabel} (${parts.join(" · ")})` : baseLabel;
    }

    // v1.9.22: compressor log rows (health check) exist for F-series via NibeGW.
    const fGw = effSeries !== "s_series" && connType === "nibegw";
    const defs = [
      // Category 1: Temperature Sensors
      ["temps", "outdoor_temp", withHint("outdoor_temp", "BT1 Utetemperatur"), true],
      ["temps", "supply_temp_s1", withHint("supply_temp_s1", "BT2 Framledning S1"), true],
      ["temps", "return_temp", withHint("return_temp", "BT3 Returledning"), true],
      ["temps", "calc_supply_s1", withHint("calc_supply_s1", "Beräknad framledning S1"), true],
      ["temps", "supply_temp_s2", withHint("supply_temp_s2", "BT2 Framledning S2", req("kräver klimatsystem 2", "requires climate system 2")), systemsCount >= 2 || mapped("supply_temp_s2")],
      ["temps", "calc_supply_s2", withHint("calc_supply_s2", "Beräknad framledning S2", req("kräver klimatsystem 2", "requires climate system 2")), systemsCount >= 2 || mapped("calc_supply_s2")],
      ["temps", "supply_temp_s3", withHint("supply_temp_s3", "BT2 Framledning S3", req("kräver klimatsystem 3", "requires climate system 3")), systemsCount >= 3 || mapped("supply_temp_s3")],
      ["temps", "calc_supply_s3", withHint("calc_supply_s3", "Beräknad framledning S3", req("kräver klimatsystem 3", "requires climate system 3")), systemsCount >= 3 || mapped("calc_supply_s3")],
      ["temps", "supply_temp_s4", withHint("supply_temp_s4", "BT2 Framledning S4", req("kräver klimatsystem 4", "requires climate system 4")), systemsCount >= 4 || mapped("supply_temp_s4")],
      ["temps", "calc_supply_s4", withHint("calc_supply_s4", "Beräknad framledning S4", req("kräver klimatsystem 4", "requires climate system 4")), systemsCount >= 4 || mapped("calc_supply_s4")],
      ["temps", "brine_in", withHint("brine_in", boreholes >= 2 ? req("Borrhål 1 in / BT10", "Borehole 1 in / BT10") : req("BT10 Köldbärare In", "BT10 Brine in"), req("kräver bergvärme", "requires ground source")), ptype === "ground" || mapped("brine_in")],
      ["temps", "brine_out", withHint("brine_out", boreholes >= 2 ? req("Borrhål 1 ut / BT11", "Borehole 1 out / BT11") : req("BT11 Köldbärare Ut", "BT11 Brine out"), req("kräver bergvärme", "requires ground source")), ptype === "ground" || mapped("brine_out")],
      ["temps", "brine_in_2", t("ent_brine_in_2"), (ptype === "ground" && boreholes >= 2) || mapped("brine_in_2")],
      ["temps", "brine_out_2", t("ent_brine_out_2"), (ptype === "ground" && boreholes >= 2) || mapped("brine_out_2")],
      ["temps", "exhaust_temp", withHint("exhaust_temp", "BT20 Frånluft", req("kräver ventilation (frånluft/FLM)", "requires ventilation (exhaust air/FLM)")), hasVent || mapped("exhaust_temp")],
      ["temps", "extract_temp", withHint("extract_temp", "BT21 Avluft", req("kräver ventilation (frånluft/FLM)", "requires ventilation (exhaust air/FLM)")), hasVent || mapped("extract_temp")],
      ["temps", "evaporator_temp", withHint("evaporator_temp", ptype === "exhaust" ? req("BT16 Förångare (frånluft)", "BT16 Evaporator (exhaust air)") : req("BT16 Förångare / Utedel", "BT16 Evaporator / outdoor unit"), req("kräver luft/vatten eller frånluft", "requires air/water or exhaust air")), ptype === "air_water" || ptype === "exhaust" || mapped("evaporator_temp")],

      // Category 2: Writable Nibe Control Registers
      ["writes", "curve_offset_s1", withHint("curve_offset_s1", "Kurvjustering S1"), true],
      ["writes", "curve_offset_s2", withHint("curve_offset_s2", "Kurvjustering S2", req("kräver klimatsystem 2", "requires climate system 2")), systemsCount >= 2 || mapped("curve_offset_s2")],
      ["writes", "curve_offset_s3", withHint("curve_offset_s3", "Kurvjustering S3", req("kräver klimatsystem 3", "requires climate system 3")), systemsCount >= 3 || mapped("curve_offset_s3")],
      ["writes", "curve_offset_s4", withHint("curve_offset_s4", "Kurvjustering S4", req("kräver klimatsystem 4", "requires climate system 4")), systemsCount >= 4 || mapped("curve_offset_s4")],
      ["writes", "heat_curve_write_s1", withHint("heat_curve_write_s1", "Värmekurva S1"), true],
      ["writes", "heat_curve_write_s2", withHint("heat_curve_write_s2", "Värmekurva S2", req("kräver klimatsystem 2", "requires climate system 2")), systemsCount >= 2 || mapped("heat_curve_write_s2")],
      ["writes", "heat_curve_write_s3", withHint("heat_curve_write_s3", "Värmekurva S3", req("kräver klimatsystem 3", "requires climate system 3")), systemsCount >= 3 || mapped("heat_curve_write_s3")],
      ["writes", "heat_curve_write_s4", withHint("heat_curve_write_s4", "Värmekurva S4", req("kräver klimatsystem 4", "requires climate system 4")), systemsCount >= 4 || mapped("heat_curve_write_s4")],
      ["writes", "stop_heating_write", withHint("stop_heating_write", "Stopp av värme / Sommargräns"), true],
      ["writes", "stop_additive_write", withHint("stop_additive_write", "Stopp av tillsats"), true],
      ["writes", "min_supply_s1_write", withHint("min_supply_s1_write", "Min framledning S1"), true],
      ["writes", "max_supply_s1_write", withHint("max_supply_s1_write", "Max framledning S1"), true],
      ["writes", "allow_heating_switch", withHint("allow_heating_switch", "Tillåt värme", req("valfri; läses, NibePilot stänger aldrig av den", "optional; read, NibePilot never turns it off")), true],
      ["writes", "fan_speed_mode", withHint("fan_speed_mode", "Fläktläge", req("kräver ventilation (frånluft/FLM)", "requires ventilation (exhaust air/FLM)")), hasVent || mapped("fan_speed_mode")],

      // Category 3: Pumps, Compressor & Runtime
      ["pumps", "degree_minutes", withHint("degree_minutes", "Gradminuter (givare)"), true],
      [
        "pumps",
        "dm_start_heating",
        withHint("dm_start_heating", "Start kompressor GM", req("valfri · kräver on/off-kompressor, snabbstart eller elpatronvakt", "optional · requires on/off compressor, fast start or heater guard")),
        cprType === "on_off" || Boolean(c.safety && c.safety.heater_guard_enabled) || Boolean((c.entities && c.entities.dm_start_heating || "").trim()),
      ],
      [
        "pumps",
        "dm_diff_start_additive",
        withHint("dm_diff_start_additive", "Startdifferens tillsats GM (48072)", req("valfri · kräver elpatronvakt + NibeGW", "optional · requires heater guard + NibeGW")),
        (connType === "nibegw" && effSeries !== "s_series" && Boolean(c.safety && c.safety.heater_guard_enabled)) || mapped("dm_diff_start_additive"),
      ],
      ["pumps", "supply_pump_speed", withHint("supply_pump_speed", "GP1 Värmebärarpump %"), true],
      ["pumps", "brine_pump_speed", withHint("brine_pump_speed", "GP2 Köldbärarpump %", req("kräver bergvärme", "requires ground source")), ptype === "ground" || mapped("brine_pump_speed")],
      ["pumps", "compressor_state", withHint("compressor_state", "Kompressorstatus PÅ/AV EP14", req("kräver on/off-kompressor", "requires on/off compressor")), cprType === "on_off" || mapped("compressor_state")],
      ["pumps", "compressor_freq", withHint("compressor_freq", "Kompressorfrekvens Hz", req("kräver inverterkompressor", "requires inverter compressor")), cprType === "inverter" || mapped("compressor_freq")],
      ["pumps", "heater_power", withHint("heater_power", "Tillsatseffekt / Elpatron kW"), true],
      ["pumps", "priority_mode", withHint("priority_mode", "Prioritet / Växelventil"), true],
      ["pumps", "pump_operating_mode", withHint("pump_operating_mode", "Pumpens driftläge (Auto/Manuellt)", req("läses bara, skrivs aldrig; Auto rekommenderas", "read only, never written; Auto recommended")), (effSeries !== "s_series" && connType === "nibegw") || mapped("pump_operating_mode")],
      ["pumps", "compressor_starts_total", withHint("compressor_starts_total", "Kompressorstarter (totalt)", req("valfri, hälsokoll", "optional, health check")), fGw || mapped("compressor_starts_total")],
      ["pumps", "compressor_hours_total", withHint("compressor_hours_total", "Kompressorns drifttid (h)", req("valfri, hälsokoll", "optional, health check")), fGw || mapped("compressor_hours_total")],
      ["pumps", "compressor_hours_hw", withHint("compressor_hours_hw", "Drifttid varmvatten (h)", req("valfri, hälsokoll", "optional, health check")), fGw || mapped("compressor_hours_hw")],
      ["temps", "hot_gas_temp", withHint("hot_gas_temp", "BT14 Hetgas", req("valfri, hälsokoll", "optional, health check")), fGw || mapped("hot_gas_temp")],
      ["temps", "suction_gas_temp", withHint("suction_gas_temp", "BT17 Suggas", req("valfri, hälsokoll", "optional, health check")), fGw || mapped("suction_gas_temp")],
      ["temps", "condenser_out_temp", withHint("condenser_out_temp", "BT12 Kondensor ut", req("valfri, hälsokoll", "optional, health check")), fGw || mapped("condenser_out_temp")],
      ["pumps", "alarm_number", withHint("alarm_number", "Larmstatus / Alarm"), true],
      ["pumps", "alarm_class1", withHint("alarm_class1", "Larm klass 1 (S-serien, 32196)", req("valfri, skiljer larm från meddelanden", "optional, tells alarms from notices")), effSeries === "s_series" || connType !== "nibegw" || mapped("alarm_class1")],
      ["pumps", "defrosting", withHint("defrosting", "Avfrostning EB100-EP14 (S-serien, 31820)", req("valfri, kod 221 under avfrostning är inget larm", "optional, code 221 during defrost is not an alarm")), effSeries === "s_series" || connType !== "nibegw" || mapped("defrosting")],
      ["pumps", "room_sensor_use_s1", withHint("room_sensor_use_s1", "Nibe rumsgivarstyrning S1", t("lbl_opt_nibe_not_temp")), true],
      ["pumps", "room_sensor_factor_s1", withHint("room_sensor_factor_s1", "Nibe rumsgivarfaktor S1", t("lbl_opt_nibe_not_temp")), true],
      ["pumps", "room_sensor_use_s2", withHint("room_sensor_use_s2", "Nibe rumsgivarstyrning S2", t("lbl_opt_nibe_not_temp") + " · " + req("kräver klimatsystem 2", "requires climate system 2")), systemsCount >= 2 || mapped("room_sensor_use_s2")],
      ["pumps", "room_sensor_factor_s2", withHint("room_sensor_factor_s2", "Nibe rumsgivarfaktor S2", t("lbl_opt_nibe_not_temp") + " · " + req("kräver klimatsystem 2", "requires climate system 2")), systemsCount >= 2 || mapped("room_sensor_factor_s2")],
      ["pumps", "room_sensor_use_s3", withHint("room_sensor_use_s3", "Nibe rumsgivarstyrning S3", t("lbl_opt_nibe_not_temp") + " · " + req("kräver klimatsystem 3", "requires climate system 3")), systemsCount >= 3 || mapped("room_sensor_use_s3")],
      ["pumps", "room_sensor_factor_s3", withHint("room_sensor_factor_s3", "Nibe rumsgivarfaktor S3", t("lbl_opt_nibe_not_temp") + " · " + req("kräver klimatsystem 3", "requires climate system 3")), systemsCount >= 3 || mapped("room_sensor_factor_s3")],
      ["pumps", "room_sensor_use_s4", withHint("room_sensor_use_s4", "Nibe rumsgivarstyrning S4", t("lbl_opt_nibe_not_temp") + " · " + req("kräver klimatsystem 4", "requires climate system 4")), systemsCount >= 4 || mapped("room_sensor_use_s4")],
      ["pumps", "room_sensor_factor_s4", withHint("room_sensor_factor_s4", "Nibe rumsgivarfaktor S4", t("lbl_opt_nibe_not_temp") + " · " + req("kräver klimatsystem 4", "requires climate system 4")), systemsCount >= 4 || mapped("room_sensor_factor_s4")],

      // Category 4: Hot Water
      ["hw", "hotwater_top", withHint("hotwater_top", "BT7 Varmvatten Topp", extHwNote), true],
      ["hw", "hotwater_charging", withHint("hotwater_charging", "BT6 Varmvatten Laddning", extHwNote), true],
      ["hw", "hotwater_demand_mode", withHint("hotwater_demand_mode", "Varmvattenläge"), true],
      ["hw", "hotwater_temp_lux", withHint("hotwater_temp_lux", "Tillfällig Lyx / Extra VV"), true],
      ["hw", "hotwater_period", withHint("hotwater_period", "VV Periodtid / Blockering", req("NibeGW; behövs för VV-läge Minimera", "NibeGW; needed for hot water mode Minimise")), connType === "nibegw" || Boolean((c.entities && c.entities.hotwater_period || "").trim())],
      ["hw", "hw_stop_eco", withHint("hw_stop_eco", "VV Stopptemp Ekonomi", req("kräver VV-AI", "requires VV-AI")), hwStrategy === "vv_ai" || mapped("hw_stop_eco")],
      ["hw", "hw_stop_normal", withHint("hw_stop_normal", "VV Stopptemp Normal", req("kräver VV-AI", "requires VV-AI")), hwStrategy === "vv_ai" || mapped("hw_stop_normal")],
      ["hw", "hw_stop_lux", withHint("hw_stop_lux", "VV Stopptemp Lyx", req("kräver VV-AI", "requires VV-AI")), hwStrategy === "vv_ai" || mapped("hw_stop_lux")],

      // Category 5: Home Sensors (Indoor, Price, Weather, Air)
      ["home", "indoor_temp_s1", t("ent_indoor_s1"), true],
      ["home", "indoor_target_s1", t("ent_indoor_target_s1"), true],
      ["home", "indoor_temp_s2", t("ent_indoor_s2"), systemsCount >= 2 || mapped("indoor_temp_s2")],
      ["home", "indoor_temp_s3", t("ent_indoor_s3"), systemsCount >= 3 || mapped("indoor_temp_s3")],
      ["home", "indoor_temp_s4", t("ent_indoor_s4"), systemsCount >= 4 || mapped("indoor_temp_s4")],
      ["home", "extra_room_1", t("ent_extra_room_1"), true],
      ["home", "extra_room_2", t("ent_extra_room_2"), true],
      ["home", "price_sensor", t("ent_price"), true],
      ["home", "house_power_sensor", t("ent_house_power"), true],
      [
        "home",
        "pump_power_sensor",
        ptype === "air_water" ? t("ent_pump_power_air") : t("ent_pump_power"),
        true,
      ],
      [
        "home",
        "pump_power_sensor_2",
        ptype === "air_water" ? t("ent_pump_power_2_air") : t("ent_pump_power_2"),
        ptype === "air_water" || Boolean(((c.entities && c.entities.pump_power_sensor_2) || "").trim()),
      ],
      [
        "home",
        "other_heat_power_sensor",
        t("ent_other_heat_power"),
        true,
      ],
      ["home", "weather_entity", t("ent_weather"), true],
      ["home", "co2_sensor", t("ent_co2"), hasVent || mapped("co2_sensor")],
      ["home", "humidity_sensor", t("ent_humidity"), hasVent || mapped("humidity_sensor")],
      ["home", "away_mode_entity", t("ent_away"), true],
    ];

    return defs;
  };

  NP.getActiveEntityDefs = function getActiveEntityDefs() {
    return NP.getEntityDefs().filter(([, , , show]) => Boolean(show));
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
    const fullVal = st + unit;
    return `<span class="ent-live-pill ent-live-ok" title="${escapeHtml(fullVal)}">● ${escapeHtml(fullVal)}</span>`;
  }

  NP.renderEntitiesListOnly = function renderEntitiesListOnly() {
    const { state, t, escapeHtml } = NP;
    const c = state.config;
    if (!c) return;
    if (NP.closeEntityPicker) NP.closeEntityPicker();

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
                const extraOtherHtml =
                  ek === "other_heat_power_sensor"
                    ? `<div class="field-desc">${escapeHtml(t("desc_other_heat_power"))}</div>` +
                      (curVal.trim()
                        ? `<input type="text" class="ent-extra-input" maxlength="60" data-cfg-str="other_heat_name" value="${escapeHtml(c.other_heat_name || "")}" placeholder="${escapeHtml(t("ph_other_heat_name"))}" aria-label="${escapeHtml(t("lbl_other_heat_name"))}" />`
                        : "")
                    : "";
                return `
                  <div class="field" id="ent-field-${escapeHtml(ek)}">
                    <div class="field-label-row">
                      <label>${escapeHtml(label)}</label>
                      ${entityStatusBadgeHtml(curVal)}
                    </div>
                    <div class="ent-picker" data-ent-key="${escapeHtml(ek)}">
                      <input type="text" class="ent-picker-input" autocomplete="off" spellcheck="false" data-cfg-str="entities.${escapeHtml(ek)}" value="${escapeHtml(curVal)}" placeholder="${escapeHtml(NP.state.lang === "en" ? "Search or paste entity_id..." : "Sök eller klistra in entity_id...")}" />
                      <button type="button" class="ent-picker-clear" aria-label="Rensa" title="Rensa" style="${curVal ? "" : "display:none;"}">×</button>
                      <button type="button" class="ent-picker-toggle" aria-label="Visa entiteter" title="Visa entiteter">▾</button>
                    </div>
                    ${extraOtherHtml}
                  </div>`;
              })
              .join("")}
          </div>
        </div>`;
    });

    document.getElementById("formEntities").innerHTML =
      html || `<div class="collapsed-hint">Inga entiteter matchar sökningen.</div>`;
  };

  // Backend requirement strings are Swedish (ENTITY_GATE_REQUIREMENTS);
  // translate the known ones for the English UI, pass the rest through.
  const REQUIREMENT_EN = {
    "kräver klimatsystem 2": "requires climate system 2",
    "kräver klimatsystem 3": "requires climate system 3",
    "kräver klimatsystem 4": "requires climate system 4",
    "kräver bergvärme": "requires ground source",
    "kräver bergvärme, 2 borrhål": "requires ground source, 2 boreholes",
    "kräver ventilation (frånluft/FLM)": "requires ventilation (exhaust air/FLM)",
    "kräver luft/vatten": "requires air/water",
    "kräver luft/vatten eller frånluft": "requires air/water or exhaust air",
    "kräver on/off-kompressor": "requires on/off compressor",
    "kräver inverterkompressor": "requires inverter compressor",
    "kräver on/off-kompressor eller snabbstart": "requires on/off compressor or fast start",
    "kräver on/off-kompressor, snabbstart eller elpatronvakt": "requires on/off compressor, fast start or heater guard",
    "kräver elpatronvakt + NibeGW": "requires heater guard + NibeGW",
    "kräver NibeGW": "requires NibeGW",
    "kräver VV-AI": "requires VV-AI",
  };

  function translateRequirement(req) {
    return REQUIREMENT_EN[req] || req;
  }

  // v1.9.13: banner for inactive entities in the config tab. Data comes
  // from GET /api/inactive-entities (see backend/ha_client.py
  // find_inactive_entities): items have a discovery candidate but no
  // stored mapping; optional lists empty voluntary slots without a
  // candidate. Nothing renders when both lists are empty.
  NP.entityLabelForKey = function entityLabelForKey(key) {
    const defs = NP.getEntityDefs ? NP.getEntityDefs() : [];
    const hit = defs.find(([, ek]) => ek === key);
    if (hit) return hit[2];
    // 1.9.22: keys without a mapping row still get a readable name.
    const en = NP.state.lang === "en";
    const extra = {
      heat_curve_s1: en ? "Heating curve S1 (read)" : "Värmekurva S1 (läsning)",
      evaporator_temp: en ? "BT16 Evaporator" : "BT16 Förångare",
      min_supply_s1_write: en ? "Min supply S1" : "Min framledning S1",
      max_supply_s1_write: en ? "Max supply S1" : "Max framledning S1",
    };
    return extra[key] || key;
  };

  NP.renderInactiveEntitiesBanner = function renderInactiveEntitiesBanner(data) {
    const { state, t, escapeHtml } = NP;
    const el = document.getElementById("inactiveEntitiesBanner");
    if (!el) return;
    const items = (data && Array.isArray(data.items) ? data.items : []).filter((it) => it && it.key);
    const optional = (data && Array.isArray(data.optional) ? data.optional : []).filter((it) => it && it.key);
    if (!items.length && !optional.length) {
      el.innerHTML = "";
      el.style.display = "none";
      return;
    }
    const reqText = (req) => {
      if (!req) return "";
      return state.lang === "en" ? translateRequirement(req) : req;
    };
    const rows = items
      .map((it) => {
        const label = NP.entityLabelForKey(it.key);
        const isUnavail = it.status === "unavailable";
        const pill = isUnavail
          ? `<span class="ent-live-pill ent-live-err">⚠ ${escapeHtml(t("banner_inactive_unavailable"))}</span>`
          : `<span class="ent-live-pill ent-live-ok">● ${escapeHtml(t("banner_inactive_available"))}</span>`;
        const hint = isUnavail
          ? `<div class="inactive-hint">${escapeHtml(t("banner_inactive_unavailable_hint"))}</div>`
          : it.gated && it.requirement
            ? `<div class="inactive-hint">${escapeHtml(t("banner_inactive_gated").replace("{req}", reqText(it.requirement)))}</div>`
            : "";
        // Only directly mappable rows jump to the field: a gated row's
        // field is hidden until its function is enabled, and an
        // unavailable row must be fixed in HA first.
        const click =
          !isUnavail && !it.gated
            ? ` data-inactive-key="${escapeHtml(it.key)}" role="button" tabindex="0" title="${escapeHtml(t("banner_inactive_jump"))}"`
            : "";
        return `
          <div class="inactive-row"${click}>
            <div class="inactive-row-main">
              <span class="inactive-label">${escapeHtml(label)}</span>
              <code class="inactive-eid">${escapeHtml(it.entity_id || "")}</code>
              ${pill}
            </div>
            ${hint}
          </div>`;
      })
      .join("");
    // v1.9.22: one short line; labels without their (hints).
    const shortLabel = (k) => String(NP.entityLabelForKey(k)).replace(/\s*\(.*\)\s*$/, "");
    const optLine = optional.length
      ? `<div class="inactive-optional">${escapeHtml(t("banner_inactive_optional_title"))}: ${optional
          .map((it) => escapeHtml(shortLabel(it.key)))
          .join(", ")}.</div>`
      : "";
    el.innerHTML = `
      <div class="inactive-banner">
        ${items.length ? `<div class="inactive-banner-title">💡 ${escapeHtml(t("banner_inactive_title").replace("{n}", String(items.length)))}</div>` : ""}
        ${rows}
        ${optLine}
      </div>`;
    el.style.display = "";
    el.querySelectorAll("[data-inactive-key]").forEach((row) => {
      row.addEventListener("click", () => NP.jumpToEntityField(row.getAttribute("data-inactive-key")));
      row.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          NP.jumpToEntityField(row.getAttribute("data-inactive-key"));
        }
      });
    });
  };

  NP.jumpToEntityField = function jumpToEntityField(key) {
    const { state } = NP;
    if (!key) return;
    // A search filter may hide the field — clear it and re-render first.
    // The banner lives outside #formEntities, so re-rendering the list
    // does not wipe it.
    const input = document.getElementById("entityFilterInput");
    if (input && input.value) {
      input.value = "";
      state.entitySearchQuery = "";
      NP.renderEntitiesListOnly();
    }
    const target = document.getElementById(`ent-field-${key}`);
    if (!target) return;
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    target.classList.add("inactive-jump-highlight");
    window.setTimeout(() => target.classList.remove("inactive-jump-highlight"), 2500);
    const pickerInput = target.querySelector(".ent-picker-input");
    if (pickerInput) pickerInput.focus({ preventScroll: true });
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
    // 0. QUICK MODES SETTINGS (Bortaläge setback options)
    // ----------------------------------------------------------------
    const qm = c.quick_modes || {};
    const qmEl = document.getElementById("formQuickModes");
    if (qmEl) {
      const isEn = state.lang === "en";
      const awayEval = (state.evaluation && state.evaluation.away) || {};
      const retVal = String(qm.away_return_at || "");
      let awayStatusPill = "";
      if (awayEval.preheat_active) {
        const hrsTxt = awayEval.hours_until_return !== null && awayEval.hours_until_return !== undefined
          ? `${NP.fmt(awayEval.hours_until_return, 1)} h`
          : "";
        awayStatusPill = `<div class="away-preheat-pill is-preheating">🔥 ${escapeHtml(
          isEn ? `Pre-heating active (${hrsTxt} until return)` : `Förvärmning aktiv (${hrsTxt} till hemkomst)`
        )}</div>`;
      } else if (retVal && awayEval.required_preheat_hours) {
        const startStr = awayEval.preheat_start_ts
          ? new Date(awayEval.preheat_start_ts * 1000).toLocaleString(isEn ? "en-GB" : "sv-SE", {
              day: "numeric",
              month: "short",
              hour: "2-digit",
              minute: "2-digit",
            })
          : "";
        const learnedN = Number(awayEval.preheat_learned_count || 0);
        const srcTxt = awayEval.preheat_estimate_source === "learned"
          ? isEn
            ? ` · learned from ${learnedN} pre-heat${learnedN === 1 ? "" : "s"}`
            : ` · lärt från ${learnedN} förvärmning${learnedN === 1 ? "" : "ar"}`
          : isEn
            ? " · rule of thumb until a pre-heat has been measured"
            : " · tumregel tills en förvärmning har mätts";
        awayStatusPill = `<div class="away-preheat-pill">⏱ ${escapeHtml(
          isEn
            ? `Estimated pre-heat start: ~${NP.fmt(awayEval.required_preheat_hours, 1)} h before return${startStr ? ` (${startStr})` : ""}${srcTxt}`
            : `Beräknad förvärmningsstart: ~${NP.fmt(awayEval.required_preheat_hours, 1)} h före hemkomst${startStr ? ` (${startStr})` : ""}${srcTxt}`
        )}</div>`;
      }
      const awayOn = NP.isAwayModeActive();
      const wasAway = state._prevAwayOn === true;
      state._prevAwayOn = awayOn;
      const awayDirty = NP.hasUnsavedAwayBoxEdits();
      if (wasAway && !awayOn && !awayDirty && state.openAdvSections) {
        state.openAdvSections.away_plan = false;
      }
      const awayOpen =
        awayOn ||
        Boolean(state.openAdvSections && state.openAdvSections.away_plan) ||
        (wasAway && !awayOn && awayDirty);
      const savedRetLabel = retVal && !awayOn
        ? (() => {
            const dt = new Date(retVal);
            const fmtStr = !Number.isNaN(dt.getTime())
              ? dt.toLocaleString(isEn ? "en-GB" : "sv-SE", { weekday: "short", hour: "2-digit", minute: "2-digit" })
              : retVal.replace("T", " ");
            return isEn
              ? `Return ${fmtStr} is saved, but Away mode is off.`
              : `Hemkomst ${fmtStr} är sparad, men Bortaläge är av.`;
          })()
        : "";
      const dropFieldHtml = c.indoor && c.indoor.enabled
        ? sliderField("indoor.away_drop_c", "lbl_away_drop", c.indoor.away_drop_c, 0, 6, 0.5, " °C", false, "desc_away_drop")
        : sliderField("quick_modes.away_curve_drop_k", "lbl_away_curve_drop", qm.away_curve_drop_k ?? 2.0, 0.5, 6.0, 0.5, " K");
      const awayTitle = isEn ? "Plan away mode" : "Planera bortaläge";
      qmEl.innerHTML =
        `<details class="adv-disclosure" data-adv-id="away_plan" ${awayOpen ? "open" : ""}>` +
        `<summary>${escapeHtml(awayTitle)}${savedRetLabel ? `<span class="away-saved-hint">${escapeHtml(savedRetLabel)}</span>` : ""}</summary>` +
        `<div class="slider-stack" style="margin-top: 10px;">` +
        `<div class="field">
           <label>${escapeHtml(t("lbl_away_return_at"))}</label>
           <div class="away-return-row">
             <input type="datetime-local" data-cfg-str="quick_modes.away_return_at" value="${escapeHtml(retVal)}" />
             ${retVal ? `<button type="button" class="btn btn-sm" id="btnClearAwayReturn">${escapeHtml(t("btn_clear_time"))}</button>` : ""}
           </div>
           <div class="helper-note">${escapeHtml(t("desc_away_return_at"))}</div>
           ${awayStatusPill}
         </div>` +
        toggleField("quick_modes.away_preheat_enabled", "lbl_away_preheat", qm.away_preheat_enabled !== false, false, "desc_away_preheat") +
        dropFieldHtml +
        selectField("quick_modes.away_hw_mode", "lbl_away_hw_mode", qm.away_hw_mode || "economy", [
          ["economy", t("opt_away_hw_eco")],
          ["blocked", t("opt_away_hw_blocked")],
          ["unchanged", t("opt_away_hw_unchanged")],
        ]) +
        `</div></details>`;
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
      const indEval = (state.evaluation && state.evaluation.indoor) || {};
      const extTargetNote = (() => {
        const extEid = String(((c.entities || {}).indoor_target_s1) || "").trim();
        if (!extEid) return "";
        const isEn = state.lang === "en";
        if (indEval.target_s1_source === "ha" && indEval.effective_target_s1 !== undefined) {
          return `<div class="field-desc" style="margin:-4px 0 8px;">${escapeHtml(
            isEn
              ? `Using HA target ${Number(indEval.effective_target_s1).toFixed(1)} °C (${extEid})`
              : `Använder HA-mål ${Number(indEval.effective_target_s1).toFixed(1)} °C (${extEid})`
          )}</div>`;
        }
        return `<div class="field-desc" style="margin:-4px 0 8px;">${escapeHtml(
          isEn
            ? `HA target (${extEid}) unavailable or outside 15–25 °C — using NibePilot value`
            : `HA-mål (${extEid}) saknas eller utanför 15–25 °C — använder NibePilots värde`
        )}</div>`;
      })();
      indoorBody =
        `<div class="slider-stack">` +
        sliderField("indoor.target_s1", "lbl_target_s1", c.indoor.target_s1, 16, 26, 0.1, " °C", false, "desc_target_s1") +
        extTargetNote +
        sliderField("indoor.gain_s1", "lbl_gain_s1", c.indoor.gain_s1, 0.5, 5.0, 0.1, " K/°", false, "desc_gain_s1") +
        extraZoneIndoor +
        `</div>` +
        subFeatureBox(
          "indoor.draft_guard_enabled",
          "lbl_draft_guard",
          Boolean(c.indoor.draft_guard_enabled),
          sliderField("indoor.draft_drop_c", "lbl_draft_drop", c.indoor.draft_drop_c ?? 0.6, 0.3, 2.0, 0.1, " °C", false, "desc_draft_drop") +
            sliderField("indoor.draft_hold_min", "lbl_draft_hold", c.indoor.draft_hold_min ?? 45, 15, 120, 5, " min", false, "desc_draft_hold"),
          "desc_draft_guard"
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
            (c.weather.sun_enabled ? numField("weather.sun_factor", "lbl_sun_factor", c.weather.sun_factor, "0.001", 0, 0.1) : "") +
            sliderField("weather.max_weather_offset", "lbl_max_weather_off", c.weather.max_weather_offset, 0.5, 6.0, 0.5, " K", true) +
            `</div>`
        );
    }
    document.getElementById("formWeather").innerHTML =
      toggleField("weather.enabled", "sec_weather_enable", c.weather.enabled, true) + weatherBody;

    // ----------------------------------------------------------------
    // 3. ELECTRICITY PRICE (1-Column Sliders + Floor Guard + Fast-Start DM)
    // ----------------------------------------------------------------
    // v1.9.43 (#74): the pace limits how fast the whole curve offset moves
    // (base, indoor, weather and price), so it is shown even when price
    // control is off.
    const aggrField = selectField("price.aggressiveness", "lbl_aggressiveness", c.price.aggressiveness || "auto", [
      ["auto", t("opt_aggr_auto")],
      ["cautious", t("opt_aggr_cautious")],
      ["normal", t("opt_aggr_normal")],
      ["active", t("opt_aggr_active")],
    ], "desc_aggressiveness");
    let priceBody = collapsedHint() + `<div class="slider-stack">${aggrField}</div>`;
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
        aggrField +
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
        indoorLimitsBox(c) +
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
        toggleField("price.include_vat", "lbl_inc_vat", c.price.include_vat, false) +
        advSection(
          "price_adv",
          `<div class="slider-stack">` +
            sliderField("price.window_hours", "lbl_window_h", c.price.window_hours, 4, 24, 1, " h") +
            sliderField(
              "price.window_hours_hw",
              "lbl_window_hw_h",
              c.price.window_hours_hw ?? 7,
              2,
              18,
              1,
              " h",
              false,
              pMode === "trading" && c.price.hourly_plan_enabled !== false ? "desc_window_hw_plan_active" : ""
            ) +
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
    const hgNow = ((state.evaluation || {}).combined || {}).heater_guard || null;
    const hgStartNote = (() => {
      if (!c.safety.heater_guard_enabled) return "";
      const isEn = state.lang === "en";
      const cfgDm = Math.round(Number(c.safety.heater_start_dm ?? -400));
      if (hgNow && hgNow.start_source === "pump" && hgNow.pump_start_dm !== null && hgNow.pump_start_dm !== undefined) {
        const pDm = Math.round(Number(hgNow.pump_start_dm));
        return `<div class="field-desc" style="margin:-4px 0 8px;">${escapeHtml(
          isEn ? `Pump says ${pDm} DM, in use` : `Pumpen säger ${pDm} GM, används`
        )}</div>`;
      }
      if (c.safety.heater_start_from_pump === false) return "";
      return `<div class="field-desc" style="margin:-4px 0 8px;">${escapeHtml(
        isEn ? `Cannot be read from pump, ${cfgDm} DM used` : `Kan inte läsas från pumpen, ${cfgDm} GM används`
      )}</div>`;
    })();
    document.getElementById("formSafety").innerHTML =
      `<div class="slider-stack">` +
      sliderField("safety.min_total_offset", "lbl_min_total_off", c.safety.min_total_offset, -10, 0, 0.5, " K") +
      sliderField("safety.max_total_offset", "lbl_max_total_off", c.safety.max_total_offset, 0, 10, 0.5, " K", true) +
      totalOffsetRange(c) +
      selectField("safety.offset_step", "lbl_offset_step", c.safety.offset_step, [
        ["1.0", t("opt_step_1k")],
        ["0.5", t("opt_step_05k")],
      ]) +
      sliderField("safety.min_write_interval_min", "lbl_write_int", c.safety.min_write_interval_min, 1, 30, 1, " min") +
      sliderField("safety.max_offset_change_per_write", "lbl_max_step_write", c.safety.max_offset_change_per_write || 1, 0.5, 4, 0.5, " K") +
      sliderField("safety.max_offset_kelvin_per_day", "lbl_max_kelvin_day", c.safety.max_offset_kelvin_per_day ?? 40, 8, 64, 2, " K", false, "desc_max_kelvin_day") +
      `</div>` +
      toggleField("safety.external_controller_active", "lbl_ext_ctrl_active", Boolean(c.safety.external_controller_active), false, "desc_ext_ctrl_active") +
      toggleField("safety.heat_stop_alert_enabled", "lbl_heat_stop_alert_en", c.safety.heat_stop_alert_enabled !== false, false, "desc_heat_stop_alert", "heat_stop_alert_enabled") +
      subFeatureBox(
        "safety.heater_guard_enabled",
        "lbl_heater_guard_en",
        c.safety.heater_guard_enabled,
        toggleField("safety.heater_start_from_pump", "lbl_heater_start_from_pump", c.safety.heater_start_from_pump !== false, false, "desc_heater_start_from_pump") +
          numField("safety.heater_start_dm", "lbl_heater_start_dm", c.safety.heater_start_dm, "10", -2000, -50) +
          hgStartNote +
          sliderField("safety.heater_margin_dm", "lbl_heater_margin_dm", c.safety.heater_margin_dm, 20, 250, 10, " GM") +
          sliderField("safety.heater_guard_indoor_drop_c", "lbl_heater_indoor_drop_c", c.safety.heater_guard_indoor_drop_c ?? 1.0, 0.2, 4.0, 0.1, " °C", false, "desc_heater_indoor_drop_c") +
          sliderField("safety.allow_heater_below_outdoor_c", "lbl_allow_heater_c", c.safety.allow_heater_below_outdoor_c ?? -20, -30, 5, 1, " °C", false, "desc_allow_heater_c") +
          toggleField("safety.heater_guard_block_price_drop", "lbl_heater_block_drop", c.safety.heater_guard_block_price_drop !== false, false, "desc_heater_block_drop") +
          sliderField("safety.heater_guard_no_drop_below_c", "lbl_heater_no_drop_c", c.safety.heater_guard_no_drop_below_c ?? -5, -20, 5, 1, " °C"),
        "desc_heater_guard"
      ) +
      subFeatureBox(
        "safety.write_notify_enabled",
        "lbl_write_notify_en",
        Boolean(c.safety.write_notify_enabled),
        `<div class="field"><label>${escapeHtml(t("lbl_write_notify_target"))}</label>` +
          `<div class="field-desc">${escapeHtml(t("desc_write_notify_target"))}</div>` +
          `<input type="text" autocomplete="off" spellcheck="false" data-cfg-str="safety.write_notify_target" value="${escapeHtml(c.safety.write_notify_target || "")}" placeholder="notify.mobile_app_... / script...." /></div>` +
          sliderField("safety.write_notify_max_per_hour", "lbl_write_notify_max", c.safety.write_notify_max_per_hour ?? 6, 1, 30, 1, " /h"),
        "desc_write_notify"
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
          selectField(
            "hotwater.vv_ai_cycle_weeks",
            "lbl_vvai_cycle_weeks",
            String(c.hotwater.vv_ai_cycle_weeks ?? 1),
            [
              ["1", t("opt_vvai_cycle_1w")],
              ["2", t("opt_vvai_cycle_2w")],
            ],
            "desc_vvai_cycle"
          ) +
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
              (c.hotwater.vv_ai_use_price
                ? sliderField("hotwater.vv_ai_price_window_hours", "lbl_vvai_price_win", c.hotwater.vv_ai_price_window_hours ?? 7, 2, 16, 1, " h")
                : "") +
              sliderField("hotwater.vv_ai_preheat_hours", "lbl_vvai_preheat", c.hotwater.vv_ai_preheat_hours ?? 1, 1, 6, 1, " h") +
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
          `<div class="field-desc" style="margin: -4px 0 10px;">${escapeHtml(t("desc_hw_minimise"))}</div>` +
          `<div class="slider-stack">` +
          sliderField("hotwater.min_comfort_temp_c", "lbl_min_comfort", c.hotwater.min_comfort_temp_c ?? 42.0, 35, 50, 1, " °C", false, "desc_min_comfort") +
          `</div>` +
          showerGuardBox +
          `<div class="info-box-section" style="margin-top: 10px;">` +
          toggleField("hotwater.vv_ai_learning_enabled", "lbl_vvai_bg_learn", c.hotwater.vv_ai_learning_enabled, false, "desc_vvai_learn") +
          (c.hotwater.vv_ai_learning_enabled
            ? selectField("hotwater.vv_ai_cycle_weeks", "lbl_vvai_cycle_weeks", String(c.hotwater.vv_ai_cycle_weeks ?? 1), [
                ["1", t("opt_vvai_cycle_1w")],
                ["2", t("opt_vvai_cycle_2w")],
              ])
            : "") +
          `</div>`;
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
    // 7. SYSTEM PROFILE
    // ----------------------------------------------------------------
    const hp = c.house_profile || {};
    const hpEl = document.getElementById("formHouseProfile");
    if (hpEl) {
      hpEl.innerHTML =
        `<div class="form-grid">` +
        selectField("house_profile.energy_class", "lbl_hp_energy_class", hp.energy_class || "B", [
          ["A", t("hp_class_a")],
          ["B", t("hp_class_b")],
          ["C", t("hp_class_c")],
          ["D", t("hp_class_d")],
          ["E", t("hp_class_e")],
          ["F", t("hp_class_f")],
          ["G", t("hp_class_g")],
          ["unknown", t("hp_class_unknown")],
        ]) +
        selectField("house_profile.thermal_mass", "lbl_hp_thermal_mass", hp.thermal_mass || "normal", [
          ["heavy", t("hp_mass_heavy")],
          ["normal", t("hp_mass_normal")],
          ["light", t("hp_mass_light")],
        ]) +
        selectField("house_profile.floors", "lbl_hp_floors", String(hp.floors || "2"), [
          ["1", t("hp_floors_1")],
          ["1.5", t("hp_floors_15")],
          ["2", t("hp_floors_2")],
          ["3", t("hp_floors_3")],
        ]) +
        selectField("house_profile.emitter_sizing", "lbl_hp_emitter_sizing", hp.emitter_sizing || "modern_rad", [
          ["floor", t("hp_emit_floor")],
          ["combo", t("hp_emit_combo")],
          ["modern_rad", t("hp_emit_modern")],
          ["older_rad", t("hp_emit_older")],
        ]) +
        `</div><div class="slider-stack" style="margin-top: 12px;">` +
        sliderField("house_profile.heated_area_m2", "lbl_hp_area", hp.heated_area_m2 ?? 150, 40, 400, 10, " m²") +
        sliderField("house_profile.compressor_kw", "lbl_hp_cpr_kw", hp.compressor_kw ?? 1.8, 0.8, 6.0, 0.1, " kW") +
        `</div>`;
    }

    const connType = prof.connection_type || "nibegw";
    const modelId = prof.model_id || "f1245";
    const modelSpec = NP.getPumpModelSpec(modelId);
    const activeProf = NP.getActiveConnectionProfile(prof);
    const effSeries = activeProf.effective_series || NP.getEffectivePumpSeries(prof);
    const connProfileHint = !activeProf.verified
      ? `<div class="helper-note warn-note" style="margin-top: 10px;">⚠️ ${escapeHtml(t("conn_profile_unverified_note"))}</div>`
      : connType === "myuplink"
      ? `<div class="helper-note" style="margin-top: 10px;">☁️ ${escapeHtml(t("myuplink_info_note"))}</div>`
      : connType === "modbus_tcp"
      ? `<div class="helper-note" style="margin-top: 10px;">🔌 ${escapeHtml(t("modbus_tcp_info_note"))}</div>`
      : "";
    const seriesLabel = effSeries === "s_series" ? (NP.state.lang === "en" ? "S-series" : "S-serie") : effSeries === "f_series" ? (NP.state.lang === "en" ? "F-series" : "F-serie") : "Auto";
    const badgeParts = [
      seriesLabel,
      cprType === "inverter" ? "Inverter" : "On/Off",
      modelSpec
        ? modelSpec.integrated_hw
          ? t("model_badge_integrated_hw")
          : t("model_badge_external_hw")
        : "",
      modelSpec && modelSpec.dual_compressor ? t("model_badge_dual_cpr") : "",
    ].filter(Boolean);
    const modelMetaNote = badgeParts.length
      ? `<div class="helper-note" style="margin-top: 10px;">🔧 <strong>${escapeHtml(prof.model_name || modelId)}</strong>: ${escapeHtml(badgeParts.join(" · "))}</div>`
      : "";
    const balanceTipNote = "";

    document.getElementById("formProfile").innerHTML =
      (ptype === "ground" ? toggleField("pump_profile.has_flm", "lbl_has_flm", prof.has_flm) : "") +
      `<div class="form-grid">` +
      `<div class="field"><label>${escapeHtml(t("lbl_model_select"))}</label><select data-cfg-str="pump_profile.model_id">${NP.buildModelSelectOptionsHtml(modelId)}</select></div>` +
      (modelId === "custom"
        ? `<div class="field"><label>${escapeHtml(t("lbl_model_name"))}</label><input type="text" data-cfg-str="pump_profile.model_name" value="${escapeHtml(prof.model_name || "")}" /></div>` +
          selectField("pump_profile.pump_series", "lbl_pump_series", prof.pump_series || "auto", [
            ["auto", t("opt_series_auto")],
            ["f_series", t("opt_series_f")],
            ["s_series", t("opt_series_s")],
          ])
        : "") +
      selectField("pump_profile.connection_type", "lbl_conn_type", connType, [
        ["nibegw", t("opt_conn_nibegw")],
        ["modbus_tcp", t("opt_conn_modbus_tcp")],
        ["myuplink", t("opt_conn_myuplink")],
        ["auto", t("opt_conn_auto")],
      ]) +
      // v1.9.15: say plainly what NibePilot can do on this connection.
      `<div class="info-box-section conn-capability conn-${escapeHtml(connType)}" style="margin-top:0;">` +
      `<strong>${escapeHtml(t("cap_title"))}</strong><br>` +
      escapeHtml(
        connType === "nibegw"
          ? t("cap_nibegw")
          : connType === "modbus_tcp"
            ? t(prof.s_control_beta ? "cap_modbus_tcp_beta" : "cap_modbus_tcp")
            : connType === "myuplink"
              ? t(prof.myuplink_control_beta ? "cap_myuplink_beta" : "cap_myuplink")
              : t("cap_auto"),
      ) +
      // v1.9.22: one line on exactly what is needed to control on this connection.
      (["nibegw", "modbus_tcp", "myuplink"].includes(connType)
        ? `<br><strong>${escapeHtml(t(`beta_rule_${connType}`))}</strong>`
        : "") +
      `</div>` +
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
      numField("location.latitude", "lbl_lat", c.location.latitude, "0.0001", -90, 90) +
      numField("location.longitude", "lbl_lon", c.location.longitude, "0.0001", -180, 180) +
      `</div>` +
      // v1.9.17: opt-in S-series control beta (Modbus TCP only).
      (connType === "modbus_tcp"
        ? `<div class="s-beta-box">` +
          toggleField("pump_profile.s_control_beta", "lbl_s_beta", Boolean(prof.s_control_beta), false, "desc_s_beta") +
          `<div class="helper-note s-beta-conflict">⚠️ ${escapeHtml(t("s_beta_conflict_note"))}</div>` +
          `<div class="helper-note">📘 <a href="${NP.GUIDE_MODBUS_URL}" target="_blank" rel="noopener">${escapeHtml(t("guide_modbus_link"))}</a></div>` +
          `</div>`
        : "") +
      // v1.9.21: opt-in myUplink control beta (offset S1 only).
      // v1.9.24: NibePilot first checks whether myUplink offers a
      // writable offset S1 for this pump (js/myuplink_check.js) and only
      // then offers the beta; otherwise it recommends a local connection.
      (connType === "myuplink"
        ? `<div class="s-beta-box">` +
          `<div class="mu-check" id="muControlCheck">${escapeHtml(t("mu_check_loading"))}</div>` +
          `<div id="muBetaToggleWrap" style="display:none;">` +
          toggleField("pump_profile.myuplink_control_beta", "lbl_mu_beta", Boolean(prof.myuplink_control_beta), false, "desc_mu_beta") +
          `<div class="helper-note s-beta-conflict">⚠️ ${escapeHtml(t("s_beta_conflict_note"))}</div>` +
          `</div>` +
          `<div id="muSmartPriceRec"></div>` +
          `</div>`
        : "") +
      modelMetaNote +
      balanceTipNote +
      connProfileHint;
    if (connType === "myuplink" && NP.refreshMyuplinkCheck) NP.refreshMyuplinkCheck(effSeries);
    if (connType === "myuplink" && NP.renderMyuplinkSmartPriceRec) NP.renderMyuplinkSmartPriceRec();

    // ----------------------------------------------------------------
    // 8. CATEGORIZED ENTITY MAPPING WITH LIVE STATUS PILLS
    // ----------------------------------------------------------------
    NP.renderEntitiesListOnly();

    // Track <details> open/close state across dynamic re-renders
    document.querySelectorAll("details.adv-disclosure[data-adv-id]").forEach((det) => {
      det.addEventListener("toggle", () => {
        if (det.dataset.advId === "away_plan" && NP.isAwayModeActive()) return;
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
      // P2-17: empty input keeps the previous value (never 0), non-numeric
      // input is dropped, and values are clamped to the field's min/max.
      const raw = String(el.value || "").trim();
      if (raw === "") return;
      let num = Number(raw);
      if (!Number.isFinite(num)) return;
      if (el.min !== "" && el.min !== undefined && el.min !== null) num = Math.max(Number(el.min), num);
      if (el.max !== "" && el.max !== undefined && el.max !== null) num = Math.min(Number(el.max), num);
      setDeep(patch, el.dataset.cfgNum, num);
    });
    document.querySelectorAll("[data-cfg-str]").forEach((el) => {
      const v = el.value.trim();
      if (
        el.dataset.cfgStr === "safety.offset_step" ||
        el.dataset.cfgStr === "pump_profile.climate_systems" ||
        el.dataset.cfgStr === "pump_profile.boreholes" ||
        el.dataset.cfgStr === "hotwater.vv_ai_cycle_weeks"
      ) {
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
    const prof = (state.config && state.config.pump_profile) || {};
    const wizModelEl = document.getElementById("wizModelId");
    const wizConnEl = document.getElementById("wizConnectionType");
    const modelId = wizModelEl ? wizModelEl.value : prof.model_id || "f1245";
    const connType = wizConnEl ? wizConnEl.value : prof.connection_type || "nibegw";
    const effSeries = NP.getEffectivePumpSeries({
      ...prof,
      model_id: modelId,
      connection_type: connType,
    });
    const hint = (k, lbl) => {
      const h = NP.getRegisterHint(k, effSeries, connType, modelId);
      return h ? `${lbl} (${h})` : lbl;
    };
    const quickKeys = [
      ["curve_offset_s1", hint("curve_offset_s1", "Kurvjustering S1")],
      ["indoor_temp_s1", "Inomhusgivare S1 (sensor.*)"],
      ["supply_pump_speed", hint("supply_pump_speed", "GP1 Pumphastighet %")],
      ["price_sensor", "Elprissensor (valfri)"],
    ];
    document.getElementById("wizQuickEntities").innerHTML = quickKeys
      .map(([k, lbl]) => {
        const curVal = ents[k] || "";
        return `
        <div class="field">
          <label>${escapeHtml(lbl)}</label>
          <div class="ent-picker" data-ent-key="${escapeHtml(k)}">
            <input type="text" class="ent-picker-input" autocomplete="off" spellcheck="false" data-wiz-ent="${escapeHtml(k)}" value="${escapeHtml(curVal)}" placeholder="Auto / sök entity_id..." />
            <button type="button" class="ent-picker-clear" aria-label="Rensa" title="Rensa" style="${curVal ? "" : "display:none;"}">×</button>
            <button type="button" class="ent-picker-toggle" aria-label="Visa entiteter" title="Visa entiteter">▾</button>
          </div>
        </div>`;
      })
      .join("");
  };
})();
