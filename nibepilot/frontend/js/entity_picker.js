/* Searchable & domain/unit-filtered Entity Picker for Home Assistant entities */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  const MAX_ITEMS = 80;

  const POWER_KEYS = new Set(["pump_power_sensor", "pump_power_sensor_2", "house_power_sensor"]);
  const ROOM_TEMP_KEYS = new Set([
    "indoor_temp_s1",
    "indoor_temp_s2",
    "indoor_temp_s3",
    "indoor_temp_s4",
    "extra_room_1",
    "extra_room_2",
  ]);
  const PUMP_TEMP_KEYS = new Set([
    "outdoor_temp",
    "supply_temp_s1",
    "return_temp",
    "calc_supply_s1",
    "supply_temp_s2",
    "calc_supply_s2",
    "supply_temp_s3",
    "calc_supply_s3",
    "supply_temp_s4",
    "calc_supply_s4",
    "brine_in",
    "brine_out",
    "brine_in_2",
    "brine_out_2",
    "exhaust_temp",
    "extract_temp",
    "evaporator_temp",
    "hotwater_top",
    "hotwater_charging",
  ]);
  const WRITE_NUMERIC_KEYS = new Set([
    "curve_offset_s1",
    "curve_offset_s2",
    "curve_offset_s3",
    "curve_offset_s4",
    "heat_curve_write_s1",
    "heat_curve_write_s2",
    "heat_curve_write_s3",
    "heat_curve_write_s4",
    "stop_heating_write",
    "stop_additive_write",
    "min_supply_s1_write",
    "max_supply_s1_write",
    "degree_minutes_write",
    "hotwater_period",
    "rmu40_sensor_s1",
    "rmu40_sensor_s2",
    "rmu40_sensor_s3",
    "rmu40_sensor_s4",
  ]);
  const DM_UNITS = new Set(["dm", "gm", "°min", "gradmin", "gm/min"]);
  const NON_DM_UNITS = new Set([
    "hz", "°c", "c", "°f", "f", "k", "w", "kw", "wh", "kwh", "%", "ppm",
    "bar", "kpa", "pa", "s", "sec", "min", "h", "hr", "hrs", "hours",
    "l/min", "kr", "sek", "eur", "nok", "dkk", "a", "v", "va", "var",
  ]);
  const FORBIDDEN_NON_DM_DC = new Set([
    "frequency", "temperature", "power", "apparent_power", "reactive_power",
    "energy", "current", "voltage", "humidity", "carbon_dioxide",
    "monetary", "timestamp", "duration", "pressure", "power_factor",
  ]);
  const DM_START_EXCLUDE_RE = /freq|frekvens|\bhz\b|additional.*heat|step.*controlled|tillsats|accessory|elpatron|cooling|kyl|current.?value|aktuellt.?v.rde|degree.?minutes?_(?:16|32|43005|40012|40018)/i;
  const DM_START_EXPLICIT_RE = /(?:47206|start[_ ]?compressor|dm.*start|start.*dm|start.*gm|degree.*minute.*start|start.*(?:heating|compressor|kompressor).*(?:dm|gm|gradminut|degree))/i;
  const DM_DIFF_ADD_EXCLUDE_RE = /freq|frekvens|\bhz\b|cooling|kyl|current.?value|aktuellt.?v.rde|(?<![0-9])(?:43005|47206|40012|40018)(?![0-9])|hot.?gas|hetgas/i;
  const DM_DIFF_ADD_EXPLICIT_RE = /(?:(?<![0-9])48072(?![0-9])|dm.*diff.*add|diff.*start.*add|startdifferens.*tillsats|add.*heat.*diff)/i;
  const DM_CURRENT_EXCLUDE_RE = /cooling|kyl|start|stop|add|tillsats|compressor|kompressor|aux|diff|hot.?gas|hetgas|bt14/i;
  const ALARM_EXCLUDE_RE = /condensor|condenser|level|reset|lower|brine|ground.*water|aa23|45171|action|delay|time|count|history|log|limit|temp|high|low|min|max|setpoint|threshold|smoke|battery|clock|next|phone|mobile|siren|burglar|security|panel|zone|armed/i;
  // v1.9.11: grid CO2-intensity sensors (Electricity Maps) are not indoor
  // air CO2. Same exclusion as backend _DISCOVERY_EXCLUDE["co2_sensor"]
  // (v1.9.10) / entity_specs.GRID_CO2_EXCLUDE_RE -- it must run before the
  // device-class shortcut below, because a grid intensity sensor can
  // itself carry device_class carbon_dioxide.
  const GRID_CO2_EXCLUDE_RE = /electricity_maps|intensit|grid|eln.t/i;

  const NIBEGW_ONLY_REGS = new Set([
    "10060", "10160", "10260", "10360",
    "40004", "40005", "40006", "40007", "40008", "40013", "40014", "40015", "40016",
    "40020", "40025", "40047", "40048", "43005", "43006", "43007", "43008", "43009", "43084", "43086",
    "43136", "41778", "43181", "43427", "43437", "43439", "45001", "47004", "47005", "47006",
    "47007", "47008", "47009", "47010", "47011", "47015", "47019", "47041", "47047",
    "47048", "47049", "47134", "47137", "47206", "47260", "47371", "47375", "47376",
    "47391", "47392", "47393", "47394", "47399", "47400", "47401", "47402", "48072", "48132",
  ]);
  // S-only holding registers (HA suffixes; the old 40026/40030 are
  // deliberately NOT here: 40026 is also the F-series NibeGW extract
  // register). 40027/40031/40057 are the real HA suffixes (off-by-one).
  const S_SERIES_ONLY_REGS = new Set(["40027", "40031", "40056", "40057", "40698", "40940", "40159", "40063"]);
  const UNVERIFIED_BARE_REGS = new Set(["40159"]);

  const MYUPLINK_FORBIDDEN_REGS = new Set(["10060", "10160", "10260", "10360", "47134", "40159"]);
  const BARE_NIBE_REG5_RE = /^[a-z0-9_]+\.nibe(?:_[sf])?_[134]\d{4}(?:_\d+)?$/;

  const WRITE_SEMANTIC_PATTERNS = {
    curve_offset_s1: /offset|kurv.*just|f.rskjut|curve.*adj/i,
    curve_offset_s2: /offset|kurv.*just|f.rskjut|curve.*adj/i,
    curve_offset_s3: /offset|kurv.*just|f.rskjut|curve.*adj/i,
    curve_offset_s4: /offset|kurv.*just|f.rskjut|curve.*adj/i,
    heat_curve_write_s1: /heat.*curve|v.rmekurva|(?:^|[^a-z0-9])curve[_ ]?s?1(?:[^a-z0-9]|$)/i,
    heat_curve_write_s2: /heat.*curve|v.rmekurva|(?:^|[^a-z0-9])curve[_ ]?s?2(?:[^a-z0-9]|$)/i,
    heat_curve_write_s3: /heat.*curve|v.rmekurva|(?:^|[^a-z0-9])curve[_ ]?s?3(?:[^a-z0-9]|$)/i,
    heat_curve_write_s4: /heat.*curve|v.rmekurva|(?:^|[^a-z0-9])curve[_ ]?s?4(?:[^a-z0-9]|$)/i,
    stop_heating_write: /stop.*heat|heat.*stop|stopp.*v.rme|sommargr.ns/i,
    stop_additive_write: /stop.*add|stopp.*tillsats|add.*stop/i,
    min_supply_s1_write: /min.*supply|min.*framledning/i,
    max_supply_s1_write: /max.*supply|max.*framledning/i,
    degree_minutes_write: /degree.*minute|gradminut|(?:^|[^a-z0-9])dm(?:[^a-z0-9]|$)|current.?value|aktuellt.?v.rde/i,
    hotwater_demand_mode: /hot.*water|varmvatten|comfort.*mode|komfortl.ge|hw.*mode|hw.*demand/i,
    hotwater_temp_lux: /lux|lyx|more.*hot.*water|extra.*varmvatten|hw.*boost|more_?hw/i,
    hotwater_period: /period.*hw|hw.*period|period.*varmvatten|periodic.*interval/i,
    fan_speed_mode: /fan|fl.kt|ventilation|(?:^|[^a-z0-9])gq2(?:[^a-z0-9]|$)/i,
    allow_heating_switch: /allow.*heat|till.t.*v.rme/i,
    rmu40_sensor_s1: /rmu/i,
    rmu40_sensor_s2: /rmu/i,
    rmu40_sensor_s3: /rmu/i,
    rmu40_sensor_s4: /rmu/i,
  };

  const FIELD_CLIMATE_SYS_RE = /_s([1-4])(?:_write)?$/;
  const ENTITY_CLIMATE_SYS_PATTERNS = [
    /(?:^|[^a-z0-9])c?s[_-]?([1-4])(?=[^a-z0-9]|$)/gi,
    /(?:^|[^a-z0-9])(?:climate[\s_-]*system|klimatsystem|heating[\s_-]*system|v.rmesystem|system|zone|zon|circuit|krets)[\s_-]*([1-4])(?=[^a-z0-9]|$)/gi,
    /(?:^|[^a-z0-9])(?:offset|v.rmekurva?|heat(?:ing)?[\s_-]*curve|kurva?|kurvjustering|f.rskjutning|rmu(?:40)?|supply|framledning)[\s_-]+([1-4])(?=[^a-z0-9]|$)/gi,
  ];

  function extractEntityClimateSystems(e) {
    const eid = String((e && e.entity_id) || "").toLowerCase();
    const fname = String((e && e.friendly_name) || "").toLowerCase();
    const txt = `${eid} ${fname}`;
    const found = new Set();
    ENTITY_CLIMATE_SYS_PATTERNS.forEach((pat) => {
      pat.lastIndex = 0;
      let m;
      while ((m = pat.exec(txt)) !== null) {
        found.add(m[1]);
      }
    });
    return found;
  }

  function getPickerActiveProfile(inputEl, profOverride) {
    if (profOverride && typeof profOverride === "object") return profOverride;
    const isWizardInput = Boolean(
      inputEl &&
        ((inputEl.hasAttribute && inputEl.hasAttribute("data-wiz-ent")) ||
          (inputEl.closest && inputEl.closest("#wizardModal")))
    );
    if (isWizardInput && typeof document !== "undefined" && document.getElementById) {
      const baseProf = (NP.state && NP.state.config && NP.state.config.pump_profile) || {};
      const wizModelEl = document.getElementById("wizModelId");
      const wizConnEl = document.getElementById("wizConnectionType");
      const wizCsEl = document.getElementById("wizClimateSystems");
      const wizNameEl = document.getElementById("wizModelName");
      const modelId = wizModelEl ? wizModelEl.value : baseProf.model_id || "custom";
      const spec = NP.getPumpModelSpec ? NP.getPumpModelSpec(modelId) : null;
      const pumpSeries =
        spec && spec.id !== "custom" && spec.series
          ? spec.series
          : modelId === "custom"
          ? "auto"
          : baseProf.pump_series || "auto";
      const wizProf = {
        ...baseProf,
        model_id: modelId,
        pump_series: pumpSeries,
        connection_type: wizConnEl ? wizConnEl.value : baseProf.connection_type || "nibegw",
        climate_systems: wizCsEl ? Number(wizCsEl.value) : baseProf.climate_systems,
        model_name: wizNameEl ? wizNameEl.value.trim() : baseProf.model_name || "",
      };
      if (NP.getActiveConnectionProfile) return NP.getActiveConnectionProfile(wizProf);
    }
    return NP.getActiveConnectionProfile
      ? NP.getActiveConnectionProfile()
      : { id: "unknown", verified: false, climate_systems: null };
  }

  function passesClimateSystemMatch(entKey, e, profOverride) {
    const m = FIELD_CLIMATE_SYS_RE.exec(String(entKey || "").trim().toLowerCase());
    if (!m) return true;
    const expected = m[1];
    const found = extractEntityClimateSystems(e);
    for (const sys of found) {
      if (sys !== expected) return false;
    }
    const prof = getPickerActiveProfile(activeInput, profOverride);
    const csCount = prof.climate_systems;
    if (
      csCount === null ||
      csCount === undefined ||
      typeof csCount === "boolean" ||
      !Number.isInteger(Number(csCount)) ||
      Number(csCount) < 1 ||
      Number(csCount) > 4
    ) {
      return false;
    }
    if (Number(csCount) > 1 && !found.has(expected)) {
      if (prof.id === "nibegw" || prof.id === "modbus_tcp") {
        const spec = getFieldSpec(entKey);
        const regSeries = prof.id === "nibegw" ? "f_series" : "s_series";
        const allowedRegs = spec && spec.verified_registers && spec.verified_registers[regSeries];
        const txt = `${(e && e.entity_id) || ""} ${(e && e.friendly_name) || ""}`.toLowerCase();
        const reg5 = extractReg5Tokens(txt);
        if (Array.isArray(allowedRegs) && allowedRegs.length > 0 && reg5.some((r) => allowedRegs.includes(r))) {
          return true;
        }
      }
      return false;
    }
    return true;
  }

  function passesWriteSemantics(entKey, e, profOverride) {
    const prof = getPickerActiveProfile(activeInput, profOverride);
    if (!passesClimateSystemMatch(entKey, e, prof)) return false;
    const pat = WRITE_SEMANTIC_PATTERNS[entKey];
    if (!pat || !e) return true;
    const eid = String(e.entity_id || "").toLowerCase();
    const txt = `${eid} ${e.friendly_name || ""}`.toLowerCase();
    const reg5 = extractReg5Tokens(txt);
    if ((prof.id === "nibegw" || prof.id === "modbus_tcp") && reg5.length > 0) {
      return passesConnectionProfile(entKey, e, prof);
    }
    if (!pat.test(txt)) return false;
    if (entKey === "degree_minutes_write" && !/degree.*minute|gradminut|(?:^|[^a-z0-9])dm(?:[^a-z0-9]|$)/i.test(txt)) {
      const unit = String(e.unit || "").trim().toLowerCase();
      if (unit && !DM_UNITS.has(unit)) return false;
      if (!DM_UNITS.has(unit) && !/current_value$/.test(eid)) return false;
    }
    return true;
  }

  function extractReg5Tokens(text) {
    const out = [];
    const re = /(?:^|[^0-9])([134]\d{4})(?=[^0-9]|$)/g;
    let m;
    while ((m = re.exec(text)) !== null) {
      out.push(m[1]);
    }
    return out;
  }

  function passesConnectionProfile(entKey, e, profOverride) {
    if (!e) return false;
    const spec = getFieldSpec(entKey);
    if (spec && spec.profile_scoped === false) return true;
    const prof = getPickerActiveProfile(activeInput, profOverride);
    if (!prof.verified) return false;
    if (
      spec &&
      Array.isArray(spec.write_domains) &&
      spec.write_domains.length > 0 &&
      Array.isArray(prof.writable_keys) &&
      prof.writable_keys.length > 0 &&
      !prof.writable_keys.includes(entKey)
    ) {
      return false;
    }
    const dom = String(e.domain || "").toLowerCase();
    const eid = String(e.entity_id || "").toLowerCase();
    const txt = `${eid} ${e.friendly_name || ""}`.toLowerCase();
    const reg5 = extractReg5Tokens(txt);
    if (prof.id === "nibegw") {
      if (/myuplink|modbus_tcp/.test(txt)) return false;
      if (entKey === "alarm_number" && dom !== "sensor") return false;
      if (reg5.some((r) => r.startsWith("3") || S_SERIES_ONLY_REGS.has(r))) return false;
      if (entKey.startsWith("curve_offset_") && (reg5.includes("40030") || reg5.includes("40031"))) return false;
      if (entKey.startsWith("heat_curve") && (reg5.includes("40026") || reg5.includes("40027"))) return false;
      if (entKey.startsWith("degree_minutes") && (reg5.includes("40012") || reg5.includes("40018"))) return false;
      const fAllowed = spec && spec.verified_registers && spec.verified_registers.f_series;
      if (reg5.length > 0 && Array.isArray(fAllowed) && fAllowed.length > 0 && !reg5.some((r) => fAllowed.includes(r))) {
        return false;
      }
      return true;
    }
    if (prof.id === "modbus_tcp") {
      if (/myuplink|nibegw/.test(txt)) return false;
      if (entKey === "alarm_number" && dom !== "sensor") return false;
      if (reg5.some((r) => NIBEGW_ONLY_REGS.has(r) || UNVERIFIED_BARE_REGS.has(r))) return false;
      const sAllowed = spec && spec.verified_registers && spec.verified_registers.s_series;
      if (reg5.length > 0 && Array.isArray(sAllowed) && sAllowed.length > 0 && !reg5.some((r) => sAllowed.includes(r))) {
        return false;
      }
      return true;
    }
    if (prof.id === "myuplink") {
      if (/nibegw|modbus/.test(txt)) return false;
      if (reg5.some((r) => MYUPLINK_FORBIDDEN_REGS.has(r))) return false;
      if (BARE_NIBE_REG5_RE.test(eid)) return false;
      const effSeries = prof.effective_series || "auto";
      if (effSeries === "s_series" && reg5.some((r) => NIBEGW_ONLY_REGS.has(r))) return false;
      if (effSeries === "f_series") {
        if (reg5.some((r) => r.startsWith("3") || S_SERIES_ONLY_REGS.has(r))) return false;
        if (entKey.startsWith("curve_offset_") && (reg5.includes("40030") || reg5.includes("40031"))) return false;
        if (entKey.startsWith("heat_curve") && (reg5.includes("40026") || reg5.includes("40027"))) return false;
        if (entKey.startsWith("degree_minutes") && (reg5.includes("40012") || reg5.includes("40018"))) return false;
      }
      return true;
    }
    return false;
  }

  function getFieldSpec(entKey) {
    const specs = (NP.state && NP.state.entitySpecs) || {};
    return specs[entKey] || null;
  }

  function passesSharedSpec(e, spec) {
    if (!e || !spec) return true;
    const dom = String(e.domain || "").toLowerCase();
    if (Array.isArray(spec.domains) && spec.domains.length > 0 && !spec.domains.includes(dom)) {
      return false;
    }
    const dc = getEntityDeviceClass(e);
    if (dc && Array.isArray(spec.forbidden_device_classes) && spec.forbidden_device_classes.includes(dc)) {
      return false;
    }
    const unit = String(e.unit || "").trim().toLowerCase();
    if (unit && Array.isArray(spec.forbidden_units) && spec.forbidden_units.includes(unit)) {
      return false;
    }
    if (spec.exclude_pattern) {
      try {
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`;
        if (new RegExp(spec.exclude_pattern, "i").test(txt)) return false;
      } catch (_err) {}
    }
    return true;
  }

  function getEntityDeviceClass(e) {
    const attrs = e && e.attributes ? e.attributes : {};
    return String(e.device_class || attrs.device_class || "").trim().toLowerCase();
  }

  function isTemperatureEntity(e) {
    const dc = getEntityDeviceClass(e);
    if (dc === "temperature") return true;
    const unit = String((e && e.unit) || "").trim().toLowerCase();
    if (unit.includes("°") || unit === "c" || unit === "f") return true;
    return false;
  }

  const NON_TOTAL_POWER_RE =
    /apparent|reactive|power_factor|power factor|channel[_ ]?[abc123]|phase[_ ]?[abc123]|(?:^|[^a-z0-9])[abc]_active_power(?:[^a-z0-9]|$)|(?:^|[^a-z0-9])l[123][_ ]?(?:active_)?power(?:[^a-z0-9]|$)/;

  function isPowerEntity(e) {
    if (!e || e.domain !== "sensor") return false;
    const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
    if (NON_TOTAL_POWER_RE.test(txt)) return false;
    const unit = String(e.unit || "").trim().toLowerCase();
    const dc = getEntityDeviceClass(e);
    if (dc === "power") return true;
    if (dc) return false;
    if (unit === "w" || unit === "kw") return true;
    if (unit) return false;
    return (
      /power|effekt/.test(txt) &&
      !/kwh|energy|energi|voltage|current|amp|temp/.test(txt)
    );
  }

  function getFilterFn(entKey) {
    const spec = getFieldSpec(entKey);
    if (POWER_KEYS.has(entKey)) {
      return (e) => passesSharedSpec(e, spec) && isPowerEntity(e);
    }
    if (ROOM_TEMP_KEYS.has(entKey)) {
      return (e) => {
        if (!e || e.domain !== "sensor" || !passesSharedSpec(e, spec)) return false;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        // P1-7: a Nibe pump sensor is never an indoor room sensor — BT*
        // (except BT50, which IS the Nibe room sensor), outdoor, supply /
        // return / brine, hot water, or any Nibe register id are excluded.
        if (/\bbt(?!50\b)\d{1,2}\b|outdoor|supply|return|framledning|retur|brine|k.ldb.rare|hot.?water|varmvatten/.test(txt)) return false;
        if (extractReg5Tokens(txt).length > 0) return false;
        if (isTemperatureEntity(e)) return true;
        return /temp|aqara|\brum\b|room|\binne\b|indoor/.test(txt);
      };
    }
    if (PUMP_TEMP_KEYS.has(entKey)) {
      return (e) => {
        if (!e || e.domain !== "sensor" || !passesSharedSpec(e, spec)) return false;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        if (entKey === "return_temp" && /degree.*minute|gradminut/.test(txt)) return false;
        // P1-7: a pump field needs a register id or a pump-name match — a
        // plain room thermometer (temperature device class, no register,
        // no BT/supply/outdoor name) must not be recommended as BT2/BT1.
        const reg5 = extractReg5Tokens(txt);
        const pumpName = /\bbt(?!50\b)\d{1,2}\b|supply|framledning|return|retur|outdoor|ute|brine|k.ldb.rare|hot.?water|varmvatten|exhaust|fr.nluft|extract|avluft|evaporator|f.r.ngare/.test(txt);
        if (reg5.length === 0 && !pumpName) return false;
        if (isTemperatureEntity(e)) return true;
        return /\bbt\d|temp|framledning|retur|supply|return|brine|outdoor|hot.*water|varmvatten|400\d\d|300\d\d/.test(txt);
      };
    }
    if (entKey === "dm_start_heating") {
      return (e) => {
        if (!e || (e.domain !== "number" && e.domain !== "sensor") || !passesSharedSpec(e, spec)) return false;
        const unit = String(e.unit || "").trim().toLowerCase();
        const dc = getEntityDeviceClass(e);
        if (dc && FORBIDDEN_NON_DM_DC.has(dc)) return false;
        if (unit && NON_DM_UNITS.has(unit)) return false;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`;
        if (DM_START_EXCLUDE_RE.test(txt)) return false;
        // P2-18: a DM unit alone is not enough — the current-GM sensor
        // (43005 etc.) also carries a DM unit. Require "start" semantics
        // (register 47206 or start + DM/GM/compressor in the name).
        // P3-11 (review): a bare "start_compressor" also counts — it is
        // the myUplink parameter name for Start compressor GM, which the
        // backend treats as a strong myUplink signal.
        return DM_START_EXPLICIT_RE.test(txt);
      };
    }
    if (entKey === "dm_diff_start_additive") {
      return (e) => {
        if (!e || (e.domain !== "number" && e.domain !== "sensor") || !passesSharedSpec(e, spec)) return false;
        const unit = String(e.unit || "").trim().toLowerCase();
        const dc = getEntityDeviceClass(e);
        if (dc && FORBIDDEN_NON_DM_DC.has(dc)) return false;
        if (unit && NON_DM_UNITS.has(unit)) return false;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`;
        if (DM_DIFF_ADD_EXCLUDE_RE.test(txt)) return false;
        return DM_DIFF_ADD_EXPLICIT_RE.test(txt);
      };
    }
    if (entKey === "degree_minutes" || entKey === "degree_minutes_write") {
      return (e) => {
        if (!e || !passesSharedSpec(e, spec)) return false;
        if (entKey === "degree_minutes_write" && e.domain !== "number") return false;
        if (entKey === "degree_minutes" && e.domain !== "sensor" && e.domain !== "number") return false;
        const unit = String(e.unit || "").trim().toLowerCase();
        const dc = getEntityDeviceClass(e);
        if (dc && FORBIDDEN_NON_DM_DC.has(dc)) return false;
        if (unit && NON_DM_UNITS.has(unit)) return false;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`;
        if (DM_CURRENT_EXCLUDE_RE.test(txt)) return false;
        return DM_UNITS.has(unit) || /degree.*minute|gradminut|43005|40940/i.test(txt);
      };
    }
    if (entKey === "compressor_freq") {
      return (e) => {
        if (!e || e.domain !== "sensor" || !passesSharedSpec(e, spec)) return false;
        const unit = String(e.unit || "").trim().toLowerCase();
        const dc = getEntityDeviceClass(e);
        if (dc === "frequency" || unit === "hz") return true;
        if (unit || dc) return false;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        return /freq|frekvens|43136|41778/.test(txt);
      };
    }
    if (WRITE_NUMERIC_KEYS.has(entKey)) {
      return (e) => e && e.domain === "number" && passesSharedSpec(e, spec);
    }
    if (entKey === "hotwater_demand_mode") {
      return (e) => e && e.domain === "select" && passesSharedSpec(e, spec);
    }
    if (entKey === "hotwater_temp_lux") {
      return (e) =>
        e && ["switch", "button", "select", "number", "input_boolean"].includes(e.domain) && passesSharedSpec(e, spec);
    }
    if (entKey === "allow_heating_switch") {
      return (e) => e && ["switch", "select", "input_boolean"].includes(e.domain) && passesSharedSpec(e, spec);
    }
    if (entKey === "fan_speed_mode") {
      return (e) => e && (e.domain === "select" || e.domain === "number") && passesSharedSpec(e, spec);
    }
    if (entKey === "alarm_number") {
      return (e) => {
        if (!e || (e.domain !== "binary_sensor" && e.domain !== "sensor") || !passesSharedSpec(e, spec)) return false;
        if (String(e.unit || "").trim()) return false;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`;
        return !ALARM_EXCLUDE_RE.test(txt);
      };
    }
    if (entKey === "weather_entity") {
      return (e) => e && e.domain === "weather";
    }
    if (entKey === "away_mode_entity") {
      return (e) =>
        e && ["input_boolean", "switch", "binary_sensor", "person", "select"].includes(e.domain);
    }
    if (entKey === "price_sensor") {
      return (e) => {
        if (!e || e.domain !== "sensor" || !passesSharedSpec(e, spec)) return false;
        const attrs = e.attributes || {};
        const hasPriceList =
          (Array.isArray(attrs.raw_today) && attrs.raw_today.length > 0) ||
          (Array.isArray(attrs.today) && attrs.today.length > 0) ||
          (Array.isArray(attrs.prices) && attrs.prices.length > 0);
        const unit = String(e.unit || "").trim().toLowerCase();
        const dc = getEntityDeviceClass(e);
        if (!hasPriceList) {
          if (dc && dc !== "monetary") return false;
          const stStr = String(e.state ?? "").trim();
          if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(stStr)) return false;
          if (unit && !/kr|sek|eur|nok|dkk|öre|ore|cent|kwh|mwh/.test(unit)) return false;
          if (
            stStr &&
            stStr.toLowerCase() !== "unknown" &&
            stStr.toLowerCase() !== "unavailable" &&
            Number.isNaN(Number(stStr.replace(",", ".")))
          ) {
            return false;
          }
        }
        if (hasPriceList || dc === "monetary" || /kr|sek|eur|nok|dkk|öre|ore|cent|kwh|mwh/.test(unit)) {
          return true;
        }
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        return /nordpool|tibber|elpris|spot|price|energi/.test(txt);
      };
    }
    if (entKey === "co2_sensor") {
      return (e) => {
        if (!e || e.domain !== "sensor" || !passesSharedSpec(e, spec)) return false;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        if (GRID_CO2_EXCLUDE_RE.test(txt)) return false;
        if (getEntityDeviceClass(e) === "carbon_dioxide") return true;
        const unit = String(e.unit || "").toLowerCase();
        return unit === "ppm" || /co2|carbon_dioxide|koldioxid/.test(txt);
      };
    }
    if (entKey === "humidity_sensor") {
      return (e) => {
        if (!e || e.domain !== "sensor" || !passesSharedSpec(e, spec)) return false;
        if (getEntityDeviceClass(e) === "humidity") return true;
        const unit = String(e.unit || "").toLowerCase();
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        return unit === "%" || /humidity|fukt/.test(txt);
      };
    }
    return (e) =>
      e && ["sensor", "number", "select", "switch", "binary_sensor"].includes(e.domain) && passesSharedSpec(e, spec);
  }

  let menuEl = null;
  let activeInput = null;
  let activePickerEl = null;
  let activeEntKey = "";
  let activeTab = "recommended";
  let filterByInputValue = false;
  let highlightedIdx = -1;
  let currentItems = [];
  let initialized = false;

  function ensureMenuEl() {
    if (menuEl && document.body.contains(menuEl)) return menuEl;
    menuEl = document.createElement("div");
    menuEl.id = "entityPickerMenu";
    menuEl.className = "ent-picker-menu";
    menuEl.setAttribute("role", "listbox");
    menuEl.setAttribute("aria-hidden", "true");
    document.body.appendChild(menuEl);

    menuEl.addEventListener("mousedown", (ev) => {
      const tabBtn = ev.target.closest("[data-picker-tab]");
      if (tabBtn) {
        ev.preventDefault();
        activeTab = tabBtn.dataset.pickerTab || "recommended";
        highlightedIdx = -1;
        renderMenu();
        return;
      }
      const itemEl = ev.target.closest("[data-picker-eid]");
      if (itemEl) {
        ev.preventDefault();
        selectEntityId(itemEl.dataset.pickerEid || "");
      }
    });

    return menuEl;
  }

  function updateClearButton(pickerEl, inputEl) {
    if (!pickerEl || !inputEl) return;
    const clearBtn = pickerEl.querySelector(".ent-picker-clear");
    if (clearBtn) {
      clearBtn.style.display = inputEl.value.trim() ? "" : "none";
    }
  }

  function positionMenu() {
    if (!menuEl || !activeInput || !activeInput.isConnected) return;
    const rect = activeInput.getBoundingClientRect();
    const vw = window.innerWidth || document.documentElement.clientWidth || 1024;
    const vh = window.innerHeight || document.documentElement.clientHeight || 768;
    const margin = 8;
    const desiredW = Math.min(Math.max(rect.width, 320), vw - margin * 2, 520);
    let left = rect.left;
    if (left + desiredW > vw - margin) {
      left = Math.max(margin, vw - desiredW - margin);
    }
    const spaceBelow = vh - rect.bottom - margin;
    const spaceAbove = rect.top - margin;
    const openUp = spaceBelow < 220 && spaceAbove > spaceBelow;
    const maxH = Math.max(160, Math.min(340, (openUp ? spaceAbove : spaceBelow) - 8));

    menuEl.style.width = `${Math.round(desiredW)}px`;
    menuEl.style.left = `${Math.round(left)}px`;
    const listEl = menuEl.querySelector(".ent-picker-list");
    if (listEl) {
      listEl.style.maxHeight = `${Math.max(120, maxH - 64)}px`;
    }
    if (openUp) {
      menuEl.style.top = "auto";
      menuEl.style.bottom = `${Math.round(vh - rect.top + 4)}px`;
    } else {
      menuEl.style.bottom = "auto";
      menuEl.style.top = `${Math.round(rect.bottom + 4)}px`;
    }
  }

  function matchesQuery(e, tokens) {
    if (!tokens.length) return true;
    const hay = `${e.entity_id || ""} ${e.friendly_name || ""} ${e.unit || ""}`.toLowerCase();
    return tokens.every((tok) => hay.includes(tok));
  }

  function renderMenu() {
    if (!activeInput || !activeInput.isConnected) {
      NP.closeEntityPicker();
      return;
    }
    const { state, escapeHtml } = NP;
    const isEn = state.lang === "en";
    const catalog = Array.isArray(state.entitiesCatalog) ? state.entitiesCatalog : [];
    const filterFn = getFilterFn(activeEntKey);
    const activeProf = getPickerActiveProfile(activeInput);
    const recommendedAll = catalog.filter((e) => NP.isRecommendedEntityCandidate(activeEntKey, e, activeProf));

    const rawQuery = filterByInputValue ? activeInput.value.trim().toLowerCase() : "";
    const tokens = rawQuery ? rawQuery.split(/\s+/).filter(Boolean) : [];

    const recMatches = recommendedAll.filter((e) => matchesQuery(e, tokens));
    const allMatches = catalog.filter((e) => matchesQuery(e, tokens));

    let usingAutoFallback = false;
    let pool = activeTab === "all" ? allMatches : recMatches;
    if (activeTab === "recommended" && recMatches.length === 0 && allMatches.length > 0) {
      pool = allMatches;
      usingAutoFallback = true;
    }

    const totalMatches = pool.length;
    currentItems = pool.slice(0, MAX_ITEMS);
    if (highlightedIdx >= currentItems.length) {
      highlightedIdx = currentItems.length - 1;
    }

    const curVal = activeInput.value.trim();
    const el = ensureMenuEl();

    const lblRec = isEn ? `Recommended (${recommendedAll.length})` : `Rekommenderade (${recommendedAll.length})`;
    const lblAll = isEn ? `All (${catalog.length})` : `Alla (${catalog.length})`;

    let bodyHtml = "";
    if (usingAutoFallback) {
      bodyHtml += `<div class="ent-picker-hint">${escapeHtml(
        isEn
          ? "No match in recommended — showing from all entities:"
          : "Ingen träff i rekommenderade — visar träffar från alla entiteter:"
      )}</div>`;
    }

    if (currentItems.length === 0) {
      const emptyMsg =
        catalog.length === 0
          ? isEn
            ? "No Home Assistant entities loaded yet."
            : "Inga Home Assistant-entiteter inlästa ännu."
          : isEn
          ? "No matching entities found. You can still paste an entity_id directly."
          : "Inga matchande entiteter hittades. Du kan ändå klistra in ett entity_id direkt.";
      bodyHtml += `<div class="ent-picker-empty">${escapeHtml(emptyMsg)}</div>`;
    } else {
      bodyHtml += currentItems
        .map((e, idx) => {
          const isSelected = curVal && curVal === e.entity_id;
          const isActive = idx === highlightedIdx;
          const cls = [
            "ent-picker-item",
            isSelected ? "selected" : "",
            isActive ? "active" : "",
          ]
            .filter(Boolean)
            .join(" ");
          const stStr = String(e.state ?? "").trim();
          const unitStr = e.unit ? ` ${e.unit}` : "";
          const badge = stStr ? `${stStr}${unitStr}` : "";
          const spec = getFieldSpec(activeEntKey);
          const writeBlocked =
            spec &&
            Array.isArray(spec.write_domains) &&
            spec.write_domains.length > 0 &&
            !spec.write_domains.includes(String(e.domain || "").toLowerCase());
          const profMismatch = !passesConnectionProfile(activeEntKey, e, activeProf);
          const isWriteField = Boolean(spec && Array.isArray(spec.write_domains) && spec.write_domains.length > 0);
          const writeSemFail = !writeBlocked && !profMismatch && isWriteField && !passesWriteSemantics(activeEntKey, e, activeProf);
          const unverified = !writeBlocked && !profMismatch && !writeSemFail && !filterFn(e);
          const warnTag = writeBlocked
            ? isEn
              ? "Incompatible write domain"
              : "Inkompatibel skrivdomän"
            : profMismatch
            ? isEn
              ? "Unverified for profile"
              : "Overifierad för profil"
            : writeSemFail
            ? isEn
              ? "Unverified write target (blocked)"
              : "Overifierat skrivmål (skrivs ej)"
            : unverified
            ? isEn
              ? "Unverified"
              : "Overifierad"
            : "";
          return `
            <div class="${cls}" role="option" aria-selected="${isSelected ? "true" : "false"}" data-picker-eid="${escapeHtml(e.entity_id)}" data-picker-idx="${idx}">
              <div class="ent-picker-item-top">
                <span class="ent-picker-name">${escapeHtml(e.friendly_name || e.entity_id)}</span>
                ${warnTag ? `<span class="ent-picker-state" style="color:${writeBlocked ? "#f87171" : "#fbbf24"};">${escapeHtml(warnTag)}</span>` : ""}
                ${badge ? `<span class="ent-picker-state">${escapeHtml(badge)}</span>` : ""}
              </div>
              <div class="ent-picker-id">${escapeHtml(e.entity_id)}</div>
            </div>`;
        })
        .join("");
    }

    const footHtml =
      totalMatches > MAX_ITEMS
        ? `<div class="ent-picker-foot">${escapeHtml(
            isEn
              ? `Showing ${MAX_ITEMS} of ${totalMatches} — type to filter`
              : `Visar ${MAX_ITEMS} av ${totalMatches} — skriv för att filtrera`
          )}</div>`
        : "";

    el.innerHTML = `
      <div class="ent-picker-head">
        <button type="button" class="ent-picker-tab ${activeTab === "recommended" ? "active" : ""}" data-picker-tab="recommended">${escapeHtml(lblRec)}</button>
        <button type="button" class="ent-picker-tab ${activeTab === "all" ? "active" : ""}" data-picker-tab="all">${escapeHtml(lblAll)}</button>
      </div>
      <div class="ent-picker-list">${bodyHtml}</div>
      ${footHtml}
    `;

    el.classList.add("open");
    el.setAttribute("aria-hidden", "false");
    positionMenu();

    if (highlightedIdx >= 0) {
      const activeItemEl = el.querySelector(`.ent-picker-item[data-picker-idx="${highlightedIdx}"]`);
      if (activeItemEl) activeItemEl.scrollIntoView({ block: "nearest" });
    }
  }

  function openForInput(inputEl, resetFilter) {
    const pickerEl = inputEl.closest(".ent-picker");
    if (!pickerEl) return;
    const isSame = activeInput === inputEl && menuEl && menuEl.classList.contains("open");
    activeInput = inputEl;
    activePickerEl = pickerEl;
    activeEntKey = pickerEl.dataset.entKey || "";
    if (!isSame) {
      activeTab = "recommended";
      highlightedIdx = -1;
    }
    if (resetFilter) {
      filterByInputValue = false;
    }
    renderMenu();
  }

  // P2-14: warning tags in the picker must actually block. An entity
  // tagged "Incompatible write domain" or "Unverified write target
  // (blocked)" cannot be selected at all; a merely unverified one
  // requires an explicit confirmation.
  function entityWarnClass(entKey, e, profOverride) {
    if (!e) return "";
    const spec = getFieldSpec(entKey);
    const writeBlocked =
      spec &&
      Array.isArray(spec.write_domains) &&
      spec.write_domains.length > 0 &&
      !spec.write_domains.includes(String(e.domain || "").toLowerCase());
    if (writeBlocked) return "blocked";
    const prof = getPickerActiveProfile(activeInput, profOverride);
    // A globally unverified (Auto) profile is already covered by the
    // global banner — only an entity-specific mismatch under a verified
    // profile earns a confirmation here.
    if (prof.verified && !passesConnectionProfile(entKey, e, prof)) return "unverified";
    const isWriteField = Boolean(spec && Array.isArray(spec.write_domains) && spec.write_domains.length > 0);
    if (isWriteField && !passesWriteSemantics(entKey, e, prof)) return "blocked";
    if (!getFilterFn(entKey)(e)) return "unverified";
    return "";
  }

  function selectEntityId(eid) {
    if (!activeInput) return;
    const warn = entityWarnClass(activeEntKey, (NP.state.entitiesCatalog || []).find((x) => x.entity_id === eid), undefined);
    if (warn === "blocked") {
      if (NP.showToast) NP.showToast(NP.t("picker_blocked_toast"));
      return;
    }
    if (warn === "unverified") {
      if (typeof window !== "undefined" && typeof window.confirm === "function") {
        if (!window.confirm(NP.t("picker_confirm_unverified"))) return;
      }
    }
    const targetInput = activeInput;
    const targetPicker = activePickerEl;
    targetInput.value = eid;
    updateClearButton(targetPicker, targetInput);
    NP.closeEntityPicker();
    targetInput.dispatchEvent(new Event("change", { bubbles: true }));
  }

  NP.closeEntityPicker = function closeEntityPicker() {
    if (menuEl) {
      menuEl.classList.remove("open");
      menuEl.setAttribute("aria-hidden", "true");
    }
    activeInput = null;
    activePickerEl = null;
    activeEntKey = "";
    highlightedIdx = -1;
    currentItems = [];
  };

  NP.refreshEntityPickerIfOpen = function refreshEntityPickerIfOpen() {
    if (activeInput && menuEl && menuEl.classList.contains("open")) {
      renderMenu();
    }
  };

  NP.initEntityPicker = function initEntityPicker() {
    if (initialized) return;
    initialized = true;
    ensureMenuEl();

    document.addEventListener("focusin", (ev) => {
      const inp = ev.target && ev.target.closest ? ev.target.closest(".ent-picker-input") : null;
      if (!inp) return;
      openForInput(inp, true);
    });

    document.addEventListener("click", (ev) => {
      const clearBtn = ev.target.closest(".ent-picker-clear");
      if (clearBtn) {
        const pickerEl = clearBtn.closest(".ent-picker");
        const inp = pickerEl ? pickerEl.querySelector(".ent-picker-input") : null;
        if (inp) {
          inp.value = "";
          updateClearButton(pickerEl, inp);
          NP.closeEntityPicker();
          inp.dispatchEvent(new Event("change", { bubbles: true }));
        }
        return;
      }

      const toggleBtn = ev.target.closest(".ent-picker-toggle");
      if (toggleBtn) {
        const pickerEl = toggleBtn.closest(".ent-picker");
        const inp = pickerEl ? pickerEl.querySelector(".ent-picker-input") : null;
        if (inp) {
          if (activeInput === inp && menuEl && menuEl.classList.contains("open")) {
            NP.closeEntityPicker();
          } else {
            inp.focus();
            openForInput(inp, true);
          }
        }
        return;
      }

      const inp = ev.target.closest(".ent-picker-input");
      if (inp && (!menuEl || !menuEl.classList.contains("open") || activeInput !== inp)) {
        openForInput(inp, true);
      }
    });

    document.addEventListener("input", (ev) => {
      const inp = ev.target && ev.target.closest ? ev.target.closest(".ent-picker-input") : null;
      if (!inp) return;
      updateClearButton(inp.closest(".ent-picker"), inp);
      activeInput = inp;
      activePickerEl = inp.closest(".ent-picker");
      activeEntKey = activePickerEl ? activePickerEl.dataset.entKey || "" : "";
      filterByInputValue = true;
      highlightedIdx = -1;
      renderMenu();
    });

    document.addEventListener("keydown", (ev) => {
      if (!activeInput || !menuEl || !menuEl.classList.contains("open")) return;
      if (ev.key === "Escape") {
        ev.preventDefault();
        NP.closeEntityPicker();
        return;
      }
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        if (currentItems.length > 0) {
          highlightedIdx = (highlightedIdx + 1) % currentItems.length;
          renderMenu();
        }
        return;
      }
      if (ev.key === "ArrowUp") {
        ev.preventDefault();
        if (currentItems.length > 0) {
          highlightedIdx = highlightedIdx <= 0 ? currentItems.length - 1 : highlightedIdx - 1;
          renderMenu();
        }
        return;
      }
      if (ev.key === "Enter" && highlightedIdx >= 0 && currentItems[highlightedIdx]) {
        ev.preventDefault();
        selectEntityId(currentItems[highlightedIdx].entity_id);
      }
    });

    document.addEventListener("mousedown", (ev) => {
      if (!menuEl || !menuEl.classList.contains("open")) return;
      if (ev.target.closest("#entityPickerMenu") || ev.target.closest(".ent-picker")) return;
      NP.closeEntityPicker();
    });

    window.addEventListener("resize", () => {
      if (menuEl && menuEl.classList.contains("open")) positionMenu();
    });

    document.addEventListener(
      "scroll",
      (ev) => {
        if (!menuEl || !menuEl.classList.contains("open")) return;
        if (ev.target && ev.target.closest && ev.target.closest("#entityPickerMenu")) return;
        positionMenu();
      },
      true
    );
  };

  NP.isRecommendedEntityCandidate = function (entKey, e, profOverride) {
    const prof = getPickerActiveProfile(activeInput, profOverride);
    return passesConnectionProfile(entKey, e, prof) && passesWriteSemantics(entKey, e, prof) && getFilterFn(entKey)(e);
  };

  // P2-2 (review, v1.9.13): save-time validation in app.js reuses the
  // picker's warning classification, so a free-text/pasted entity id
  // (or an auto-discovery result) that the picker would have blocked
  // cannot slip past via Save. "blocked" = incompatible write domain
  // or failed write semantics; "unverified" = profile/semantic
  // mismatch under a verified profile; "" = no warning. Unknown ids
  // (not in the entities catalog) return "" — the backend still
  // blocks their writes fail-closed.
  NP.entityWarnClass = function (entKey, e, profOverride) {
    return entityWarnClass(entKey, e, profOverride);
  };
})();
