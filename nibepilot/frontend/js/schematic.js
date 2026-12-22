/* NibePilot Architectural SVG Flow Schematic – High-Legibility Temperatures & Zero Text Overlap */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  function buildPumpImpellerSvg(cx, cy, color, label, pctVal, isSpinning, badgeAbove = true) {
    const { fmt, escapeHtml } = NP;
    const spinCls = isSpinning ? "impeller-spin" : "";
    const txt = pctVal !== null && pctVal !== undefined ? `${label} ${fmt(pctVal, 0, "%")}` : label;
    const by = badgeAbove ? -38 : 22;
    return `
      <g transform="translate(${cx}, ${cy})">
        <circle cx="0" cy="0" r="16" fill="var(--sch-impeller)" stroke="${color}" stroke-width="2.4" />
        <g class="${spinCls}">
          <circle cx="0" cy="0" r="3" fill="${color}" />
          <path d="M 0 -3 C 4 -7 8 -4 7 0 C 7 4 3 4 0 3 C -4 7 -8 4 -7 0 C -7 -4 -3 -4 0 -3 Z" fill="${color}" opacity="0.92" />
        </g>
        <rect x="-43" y="${by - 2}" width="86" height="23" rx="8" fill="var(--sch-chip)" stroke="${color}" stroke-width="1.3" />
        <text x="0" y="${by + 14}" text-anchor="middle" fill="var(--sch-text)" font-size="12.5" font-weight="800">${escapeHtml(txt)}</text>
      </g>`;
  }

  function buildSourceGraphicSvg(ptype, tel, diag, isRunning, boreholes, cprText, cprColor) {
    const { t, fmt, escapeHtml } = NP;
    if (ptype === "exhaust") {
      const dt = diag.air_delta_t !== null && diag.air_delta_t !== undefined ? `ΔT ${fmt(diag.air_delta_t, 1, " K")}` : "";
      return `
        <g transform="translate(14, 44)">
          <rect x="0" y="0" width="200" height="278" rx="16" fill="var(--sch-panel)" stroke="var(--sch-stroke)" stroke-width="1.5" />
          <text x="18" y="28" fill="var(--sch-accent)" font-size="13.5" font-weight="700">${escapeHtml(t("sch_exhaust_loop"))}</text>
          <rect x="62" y="44" width="76" height="76" rx="14" fill="var(--sch-well)" stroke="var(--sch-accent)" stroke-width="1.5" />
          <g transform="translate(100, 82)">
            <circle cx="0" cy="0" r="27" fill="none" stroke="var(--sch-well-stroke)" stroke-width="2" />
            <g class="${isRunning ? "impeller-spin" : ""}">
              <path d="M 0 -4 C 10 -18 22 -8 14 2 C 18 12 6 22 -2 12 C -12 18 -22 6 -12 -2 C -18 -12 -6 -22 0 -4 Z" fill="var(--sch-accent)" opacity="0.88" />
              <circle cx="0" cy="0" r="5" fill="#e2e8f0" />
            </g>
          </g>
          <text x="18" y="150" fill="var(--sch-text-dim)" font-size="12">${escapeHtml(t("sch_exhaust_air"))}</text>
          <text x="18" y="174" fill="#fbbf24" font-size="20" font-weight="800">${escapeHtml(fmt(tel.exhaust_temp, 1, " °C"))}</text>
          <text x="18" y="208" fill="var(--sch-text-dim)" font-size="12">${escapeHtml(t("sch_extract_air"))}</text>
          <text x="18" y="232" fill="var(--sch-accent)" font-size="20" font-weight="800">${escapeHtml(fmt(tel.extract_temp, 1, " °C"))}</text>
          ${dt ? `<rect x="18" y="244" width="112" height="24" rx="7" fill="var(--sch-badge)" /><text x="74" y="260" text-anchor="middle" fill="var(--sch-accent-soft)" font-size="12" font-weight="700">${escapeHtml(dt)}</text>` : ""}
        </g>`;
    }

    if (ptype === "air_water") {
      return `
        <g transform="translate(14, 44)">
          <rect x="0" y="0" width="200" height="278" rx="16" fill="var(--sch-panel)" stroke="var(--sch-stroke)" stroke-width="1.5" />
          <text x="18" y="28" fill="var(--sch-accent)" font-size="13.5" font-weight="700">${escapeHtml(t("sch_air_loop"))}</text>
          <rect x="24" y="44" width="152" height="88" rx="10" fill="url(#nibeCabinetGrad)" stroke="#94a3b8" stroke-width="1.4" />
          <circle cx="76" cy="88" r="32" fill="var(--sch-well)" stroke="var(--sch-stroke)" stroke-width="2.5" />
          <g transform="translate(76, 88)">
            <g class="${isRunning ? "impeller-spin" : ""}">
              <path d="M 0 -3 C 12 -22 26 -8 14 3 C 22 14 6 26 -3 14 C -14 22 -26 6 -14 -3 C -22 -14 -6 -26 0 -3 Z" fill="var(--sch-accent)" opacity="0.9" />
              <circle cx="0" cy="0" r="5" fill="#cbd5e1" />
            </g>
          </g>
          <line x1="126" y1="54" x2="126" y2="122" stroke="#64748b" stroke-width="1.5" />
          <text x="150" y="74" text-anchor="middle" fill="#0f172a" font-size="10" font-weight="800">NIBE</text>
          <text x="18" y="154" fill="var(--sch-text-dim)" font-size="12">${escapeHtml(t("kpi_outdoor"))}</text>
          <text x="18" y="176" fill="var(--sch-text)" font-size="19" font-weight="800">${escapeHtml(fmt(tel.outdoor_temp, 1, " °C"))}</text>
          <text x="18" y="200" fill="var(--sch-text-dim)" font-size="12">${escapeHtml(t("sch_evaporator"))}</text>
          <text x="18" y="222" fill="var(--sch-accent)" font-size="19" font-weight="800">${escapeHtml(fmt(tel.evaporator_temp, 1, " °C"))}</text>
          <!-- v1.9.38 (#21): on air/water the compressor sits in the outdoor unit -->
          <rect x="14" y="234" width="172" height="34" rx="9" fill="#0b1220" stroke="${cprColor}" stroke-width="1.8" />
          <text x="26" y="256" fill="#cbd5e1" font-size="12" font-weight="600">${escapeHtml(t("sch_compressor"))}</text>
          <text x="176" y="257" text-anchor="end" fill="${cprColor}" font-size="17" font-weight="800">${escapeHtml(cprText)}</text>
        </g>`;
    }

    const dt = diag.kb_delta_t !== null && diag.kb_delta_t !== undefined ? `KB ΔT ${fmt(diag.kb_delta_t, 1, " K")}` : "";
    if (Number(boreholes) >= 2) {
      const hole = t("sch_hole");
      return `
      <g transform="translate(14, 44)">
        <rect x="0" y="0" width="200" height="278" rx="16" fill="var(--sch-panel)" stroke="var(--sch-stroke)" stroke-width="1.5" />
        <text x="18" y="26" fill="var(--sch-accent)" font-size="13.5" font-weight="700">${escapeHtml(t("sch_ground_loop"))}</text>
        <text x="18" y="52" fill="var(--sch-text-dim)" font-size="12" font-weight="700">${escapeHtml(hole)} 1</text>
        <text x="18" y="74" fill="var(--sch-text-dim)" font-size="12">${escapeHtml(t("sch_brine_in"))}</text>
        <text x="18" y="96" fill="var(--sch-accent)" font-size="18" font-weight="800">${escapeHtml(fmt(tel.brine_in, 1, " °C"))}</text>
        <text x="18" y="118" fill="var(--sch-text-dim)" font-size="12">${escapeHtml(t("sch_brine_out"))}</text>
        <text x="18" y="140" fill="var(--sch-accent-2)" font-size="18" font-weight="800">${escapeHtml(fmt(tel.brine_out, 1, " °C"))}</text>
        <text x="18" y="166" fill="var(--sch-text-dim)" font-size="12" font-weight="700">${escapeHtml(hole)} 2</text>
        <text x="18" y="188" fill="var(--sch-text-dim)" font-size="12">${escapeHtml(t("sch_brine_in"))}</text>
        <text x="18" y="210" fill="var(--sch-accent)" font-size="18" font-weight="800">${escapeHtml(fmt(tel.brine_in_2, 1, " °C"))}</text>
        <text x="18" y="232" fill="var(--sch-text-dim)" font-size="12">${escapeHtml(t("sch_brine_out"))}</text>
        <text x="18" y="254" fill="var(--sch-accent-2)" font-size="18" font-weight="800">${escapeHtml(fmt(tel.brine_out_2, 1, " °C"))}</text>
      </g>`;
    }
    return `
      <g transform="translate(14, 44)">
        <rect x="0" y="0" width="200" height="278" rx="16" fill="var(--sch-panel)" stroke="var(--sch-stroke)" stroke-width="1.5" />
        <text x="18" y="28" fill="var(--sch-accent)" font-size="13.5" font-weight="700">${escapeHtml(t("sch_ground_loop"))}</text>
        <rect x="142" y="44" width="42" height="214" rx="21" fill="var(--sch-well)" stroke="var(--sch-well-stroke)" stroke-width="1.5" />
        <path d="M 155 52 V 232 A 8 8 0 0 0 171 232 V 52" fill="none" stroke="url(#brineLoopGrad)" stroke-width="4" stroke-linecap="round" />
        <text x="18" y="74" fill="var(--sch-text-dim)" font-size="13.5" font-weight="600">${escapeHtml(t("sch_brine_in"))}</text>
        <text x="18" y="104" fill="var(--sch-accent)" font-size="24" font-weight="800">${escapeHtml(fmt(tel.brine_in, 1, " °C"))}</text>
        <text x="18" y="162" fill="var(--sch-text-dim)" font-size="13.5" font-weight="600">${escapeHtml(t("sch_brine_out"))}</text>
        <text x="18" y="192" fill="var(--sch-accent-2)" font-size="24" font-weight="800">${escapeHtml(fmt(tel.brine_out, 1, " °C"))}</text>
        ${dt ? `<rect x="18" y="230" width="114" height="28" rx="8" fill="var(--sch-badge)" stroke="var(--sch-well-stroke)" /><text x="75" y="249" text-anchor="middle" fill="var(--sch-accent-soft)" font-size="13" font-weight="800">${escapeHtml(dt)}</text>` : ""}
      </g>`;
  }

  function buildRadiatorUnitSvg(x, y, scale, isHeatingActive) {
    const finFill = isHeatingActive ? "url(#radFinActive)" : "url(#radFinIdle)";
    const finStroke = isHeatingActive ? "#ea580c" : "#475569";
    const pipeTop = isHeatingActive ? "#ef4444" : "#64748b";
    const pipeBot = isHeatingActive ? "#38bdf8" : "#475569";

    let fins = "";
    for (let i = 0; i < 7; i++) {
      const fx = 12 + i * 11;
      fins += `
        <rect x="${fx}" y="12" width="8" height="48" rx="4" fill="${finFill}" stroke="${finStroke}" stroke-width="1" />
        <line x1="${fx + 2.5}" y1="16" x2="${fx + 2.5}" y2="56" stroke="rgba(255,255,255,0.22)" stroke-width="1" stroke-linecap="round" />`;
    }

    const heatWaves = isHeatingActive
      ? `
        <path d="M 24 6 Q 21 2 24 -2 T 24 -10" fill="none" stroke="#fb923c" stroke-width="1.6" stroke-linecap="round" opacity="0.85" />
        <path d="M 48 6 Q 45 2 48 -2 T 48 -10" fill="none" stroke="#fb923c" stroke-width="1.6" stroke-linecap="round" opacity="0.85" />
        <path d="M 72 6 Q 69 2 72 -2 T 72 -10" fill="none" stroke="#fb923c" stroke-width="1.6" stroke-linecap="round" opacity="0.85" />`
      : "";

    return `
      <g transform="translate(${x}, ${y}) scale(${scale})">
        ${heatWaves}
        <path d="M 0 18 H 12" stroke="${pipeTop}" stroke-width="3.2" stroke-linecap="round" />
        <path d="M 0 54 H 12" stroke="${pipeBot}" stroke-width="3.2" stroke-linecap="round" />
        <rect x="10" y="15" width="78" height="5.5" rx="2.5" fill="${pipeTop}" opacity="0.9" />
        <rect x="10" y="51.5" width="78" height="5.5" rx="2.5" fill="${pipeBot}" opacity="0.9" />
        <rect x="87" y="15.5" width="4" height="4.5" rx="1" fill="#cbd5e1" />
        ${fins}
        <rect x="3" y="13" width="6" height="10" rx="1.5" fill="#94a3b8" />
        <rect x="-4" y="8" width="9" height="7" rx="2.5" fill="#f8fafc" stroke="#64748b" stroke-width="1" />
      </g>`;
  }

  function buildFloorHeatingUnitSvg(x, y, scale, isHeatingActive) {
    const coilStroke = isHeatingActive ? "url(#floorCoilActive)" : "#475569";
    const floorLine = isHeatingActive ? "#fb923c" : "#64748b";
    const waves = isHeatingActive
      ? `
        <path d="M 22 7 Q 19 3 22 -1 T 22 -8" fill="none" stroke="#fb923c" stroke-width="1.6" stroke-linecap="round" opacity="0.85" />
        <path d="M 48 7 Q 45 3 48 -1 T 48 -8" fill="none" stroke="#fb923c" stroke-width="1.6" stroke-linecap="round" opacity="0.85" />
        <path d="M 74 7 Q 71 3 74 -1 T 74 -8" fill="none" stroke="#fb923c" stroke-width="1.6" stroke-linecap="round" opacity="0.85" />`
      : "";

    return `
      <g transform="translate(${x}, ${y}) scale(${scale})">
        ${waves}
        <rect x="4" y="12" width="88" height="52" rx="7" fill="var(--sch-floor)" stroke="var(--sch-stroke-dim)" stroke-width="1.4" />
        <line x1="6" y1="13" x2="90" y2="13" stroke="${floorLine}" stroke-width="2.6" stroke-linecap="round" />
        <path d="M 10 23 H 78 A 5.5 5.5 0 0 1 78 34 H 18 A 5.5 5.5 0 0 0 18 45 H 78 A 5.5 5.5 0 0 1 78 56 H 10"
              fill="none" stroke="${coilStroke}" stroke-width="3.4" stroke-linecap="round" />
      </g>`;
  }

  function buildEmitterArtworkSvg(emitterType, isHeatingActive) {
    // Strictly placed in dedicated right column (x = 796..894) — guaranteed zero overlap with left text column!
    if (emitterType === "floor") {
      return buildFloorHeatingUnitSvg(796, 224, 0.96, isHeatingActive);
    }
    if (emitterType === "combo") {
      return (
        buildRadiatorUnitSvg(798, 198, 0.84, isHeatingActive) +
        `<line x1="794" y1="258" x2="888" y2="258" stroke="var(--sch-stroke-dim)" stroke-width="1" stroke-dasharray="3 3" />` +
        buildFloorHeatingUnitSvg(796, 266, 0.84, isHeatingActive)
      );
    }
    return buildRadiatorUnitSvg(796, 224, 0.96, isHeatingActive);
  }

  NP.renderSchematic = function renderSchematic() {
    const { state, t, fmt, hwModeName, escapeHtml } = NP;
    const tel = state.telemetry || {};
    const diag = (state.evaluation && state.evaluation.diagnostics) || {};
    const hw = (state.evaluation && state.evaluation.hotwater) || {};
    const prof = (state.config && state.config.pump_profile) || {};
    const ptype = prof.pump_type || "ground";
    const cprType = prof.compressor_type || "on_off";
    const emitterType = prof.emitter_type || "radiators";
    const climSys = Number(prof.climate_systems || 1);
    const boreholes = Number(prof.boreholes || 1);
    const modelLabel = escapeHtml((prof.model_name || "NIBE").toUpperCase());

    const cprHz = Number(tel.compressor_freq || 0);
    const isRunning = Boolean(tel.compressor_running) || cprHz > 5;
    const prio = String(tel.priority_mode || "heating").toLowerCase();
    const isHw = prio.includes("hot") || prio.includes("varm") || prio === "20";
    const isHwFlow = isHw && isRunning;
    const isHeatingFlow = !isHw && isRunning;
    const heaterKw = Number(tel.heater_power || 0);
    const gp1Speed = tel.supply_pump_speed;
    const gp2Speed = tel.brine_pump_speed;

    document.getElementById("priorityBadge").textContent = !isRunning
      ? state.lang === "en"
        ? "Standby / Heating OFF"
        : "Vila / Värme AV"
      : isHw
      ? t("sch_valve_hw")
      : t("sch_valve_heat");
    const typeLabel = ptype === "ground" ? t("opt_ground") : ptype === "exhaust" ? t("opt_exhaust") : t("opt_air_water");
    document.getElementById("schematicSubtitle").textContent = `${typeLabel} • VB ΔT: ${fmt(diag.vb_delta_t, 1, " K")}${
      ptype === "ground" && diag.kb_delta_t !== null
        ? ` • KB ΔT: ${fmt(diag.kb_delta_t, 1, " K")}${
            boreholes >= 2 && diag.kb_delta_t_2 !== null && diag.kb_delta_t_2 !== undefined
              ? ` / ${fmt(diag.kb_delta_t_2, 1, " K")}`
              : ""
          }`
        : ""
    }`;

    const cprColor = isRunning ? "#30d158" : "#64748b";
    const ledColor = heaterKw > 0.1 ? "#ff9f0a" : isRunning ? "#30d158" : "#38bdf8";
    const cprText =
      cprType === "inverter" && tel.compressor_freq !== null && tel.compressor_freq !== undefined
        ? fmt(cprHz, 0, " Hz")
        : isRunning
        ? t("sch_cpr_on")
        : t("sch_cpr_off");

    const emitterTitle =
      emitterType === "floor"
        ? t("sch_emit_floor")
        : emitterType === "combo"
        ? t("sch_emit_combo")
        : t("sch_emit_radiators");

    const s2LineSvg =
      climSys >= 2
        ? `<text x="618" y="294" fill="var(--sch-text-dim)" font-size="12.5">S2: <tspan fill="var(--sch-text)" font-weight="700">${escapeHtml(fmt(tel.supply_temp_s2, 1, " °C"))}</tspan></text>`
        : "";

    const gp2Spin =
      gp2Speed !== null && gp2Speed !== undefined ? Number(gp2Speed) > 2 : isRunning;
    const gp1Spin =
      gp1Speed !== null && gp1Speed !== undefined ? Number(gp1Speed) > 2 : isRunning;

    // Hydraulic flow states:
    // 1. Active heating (compressor ON + heating): RED/ORANGE supply, BLUE return
    // 2. Active hot water (compressor ON + HW): AMBER supply, BLUE HW return
    // 3. Standby circulation (compressor OFF + GP1 running, e.g. 40%): BLUE animated supply & return
    // 4. Completely still (compressor OFF + GP1 = 0%): NO animated lines at all
    const isIdleCirc = !isRunning && gp1Spin;
    const mainSupplyColor = isHwFlow
      ? "#f59e0b"
      : isHeatingFlow
      ? "url(#gradHot)"
      : isIdleCirc
      ? "var(--sch-accent)"
      : "var(--sch-pipe-idle)";
    const gp1IconColor = isHwFlow ? "#f59e0b" : isHeatingFlow ? "#fb923c" : isIdleCirc ? "var(--sch-accent)" : "#64748b";
    const hwBranchActive = isHwFlow || (isIdleCirc && isHw);
    const hwBranchColor = isHwFlow ? "#f59e0b" : isIdleCirc && isHw ? "var(--sch-accent)" : "var(--sch-pipe-idle)";
    const heatBranchActive = isHeatingFlow || (isIdleCirc && !isHw);
    const heatBranchColor = isHeatingFlow ? "#ef4444" : isIdleCirc && !isHw ? "var(--sch-accent)" : "var(--sch-pipe-idle)";
    const brineInColor = gp2Spin ? "var(--sch-accent)" : "var(--sch-pipe-dim)";
    const brineOutColor = gp2Spin ? "var(--sch-accent-2)" : "var(--sch-pipe-dim-2)";

    const svg = `
      <svg viewBox="0 0 920 370" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <pattern id="techGrid" width="24" height="24" patternUnits="userSpaceOnUse">
            <path d="M 24 0 L 0 0 0 24" fill="none" stroke="var(--sch-grid)" stroke-width="1" />
          </pattern>
          <linearGradient id="nibeCabinetGrad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#f8fafc" />
            <stop offset="55%" stop-color="#e2e8f0" />
            <stop offset="100%" stop-color="#cbd5e1" />
          </linearGradient>
          <linearGradient id="nibeXrayGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#0f172a" />
            <stop offset="100%" stop-color="#17253d" />
          </linearGradient>
          <linearGradient id="brineLoopGrad" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stop-color="#0284c7" />
            <stop offset="100%" stop-color="#38bdf8" />
          </linearGradient>
          <linearGradient id="gradHot" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stop-color="#f97316" />
            <stop offset="100%" stop-color="#ef4444" />
          </linearGradient>
          <linearGradient id="radFinActive" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#ef4444" />
            <stop offset="58%" stop-color="#f97316" />
            <stop offset="100%" stop-color="#38bdf8" />
          </linearGradient>
          <linearGradient id="radFinIdle" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#334155" />
            <stop offset="100%" stop-color="#1e293b" />
          </linearGradient>
          <linearGradient id="floorCoilActive" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#ef4444" />
            <stop offset="55%" stop-color="#fb923c" />
            <stop offset="100%" stop-color="#38bdf8" />
          </linearGradient>
          <linearGradient id="hwTankGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#ef4444" />
            <stop offset="55%" stop-color="#f59e0b" />
            <stop offset="100%" stop-color="#0284c7" />
          </linearGradient>
          <filter id="softShadow" x="-10%" y="-10%" width="125%" height="125%">
            <feDropShadow dx="0" dy="6" stdDeviation="6" flood-color="#000000" flood-opacity="var(--sch-shadow-opacity)" />
          </filter>
        </defs>

        <rect x="0" y="0" width="920" height="370" fill="url(#techGrid)" />

        <!-- Brine / Air Pipes (Left <-> Nibe Cabinet) -->
        <path d="M 214 134 L 306 134" stroke="var(--sch-pipe-brine-in)" stroke-width="9" fill="none" stroke-linecap="round" />
        <path d="M 214 134 L 306 134" stroke="${brineInColor}" stroke-width="4.5" fill="none" class="${gp2Spin ? "pipe-active" : ""}" />

        <path d="M 306 232 L 214 232" stroke="var(--sch-pipe-brine-out)" stroke-width="9" fill="none" stroke-linecap="round" />
        <path d="M 306 232 L 214 232" stroke="${brineOutColor}" stroke-width="4.5" fill="none" class="${gp2Spin ? "pipe-active" : ""}" />

        ${ptype === "ground" ? buildPumpImpellerSvg(260, 134, gp2Spin ? "var(--sch-accent)" : "#64748b", "GP2", gp2Speed, gp2Spin, true) : ""}

        <!-- Supply Pipe (Nibe -> GP1 -> 3-Way Valve) -->
        <path d="M 482 164 L 564 164" stroke="var(--sch-pipe-supply)" stroke-width="10" fill="none" stroke-linecap="round" />
        <path d="M 482 164 L 564 164" stroke="${mainSupplyColor}" stroke-width="5" fill="none" class="${gp1Spin ? "pipe-active" : ""}" />

        ${buildPumpImpellerSvg(520, 164, gp1IconColor, "GP1", gp1Speed, gp1Spin, true)}

        <!-- 3-Way Valve -> Hot Water Tank -->
        <path d="M 564 147 L 564 82 L 602 82" stroke="var(--sch-pipe-hw)" stroke-width="9" fill="none" stroke-linejoin="round" />
        <path d="M 564 147 L 564 82 L 602 82" stroke="${hwBranchColor}" stroke-width="4.5" fill="none" class="${hwBranchActive ? "pipe-active" : ""}" />

        <!-- 3-Way Valve -> House Emitters -->
        <path d="M 564 181 L 564 234 L 602 234" stroke="var(--sch-pipe-heat)" stroke-width="9" fill="none" stroke-linejoin="round" />
        <path d="M 564 181 L 564 234 L 602 234" stroke="${heatBranchColor}" stroke-width="4.5" fill="none" class="${heatBranchActive ? "pipe-active" : ""}" />

        <!-- Return Pipes: inactive branch dimmed underneath, active branch (HW tank OR House) highlighted on top -->
        ${
          isHw
            ? `
          <path d="M 602 320 L 452 320 L 452 304" stroke="var(--sch-pipe-return)" stroke-width="8.5" fill="none" stroke-linejoin="round" />
          <path d="M 602 320 L 452 320 L 452 304" stroke="var(--sch-pipe-dim-2)" stroke-width="4" fill="none" />
          <path d="M 602 122 L 588 122 L 588 320 L 452 320 L 452 304" stroke="var(--sch-pipe-return)" stroke-width="8.5" fill="none" stroke-linejoin="round" />
          <path d="M 602 122 L 588 122 L 588 320 L 452 320 L 452 304" stroke="${hwBranchActive ? "var(--sch-accent)" : "var(--sch-pipe-dim)"}" stroke-width="4" fill="none" class="${hwBranchActive ? "pipe-active" : ""}" />`
            : `
          <path d="M 602 122 L 588 122 L 588 320" stroke="var(--sch-pipe-return)" stroke-width="8.5" fill="none" stroke-linejoin="round" />
          <path d="M 602 122 L 588 122 L 588 320" stroke="var(--sch-pipe-dim-2)" stroke-width="4" fill="none" />
          <path d="M 602 320 L 452 320 L 452 304" stroke="var(--sch-pipe-return)" stroke-width="8.5" fill="none" stroke-linejoin="round" />
          <path d="M 602 320 L 452 320 L 452 304" stroke="${heatBranchActive ? "var(--sch-accent-2)" : "var(--sch-pipe-dim)"}" stroke-width="4" fill="none" class="${heatBranchActive ? "pipe-active" : ""}" />`
        }

        <!-- 3-Way Valve Badge -->
        <g transform="translate(564, 164)">
          <circle cx="0" cy="0" r="17" fill="var(--sch-valve)" stroke="#a855f7" stroke-width="2.4" />
          <text x="0" y="4.5" text-anchor="middle" fill="var(--sch-valve-text)" font-size="11" font-weight="800">${isHw ? "VV" : "VB"}</text>
        </g>

        <!-- LEFT: Energy Source -->
        ${buildSourceGraphicSvg(ptype, tel, diag, isRunning, boreholes, cprText, cprColor)}

        <!-- CENTER: Wider, High-Contrast Realistic Nibe Heat Pump Cabinet -->
        <g transform="translate(306, 18)" filter="url(#softShadow)">
          <rect x="10" y="302" width="156" height="12" rx="3" fill="#0f172a" stroke="#334155" stroke-width="1" />
          <rect x="20" y="314" width="18" height="5" rx="2" fill="#475569" />
          <rect x="138" y="314" width="18" height="5" rx="2" fill="#475569" />

          <rect x="0" y="0" width="176" height="304" rx="13" fill="url(#nibeCabinetGrad)" stroke="#94a3b8" stroke-width="1.6" />
          <line x1="10" y1="4" x2="10" y2="300" stroke="rgba(255,255,255,0.65)" stroke-width="1.2" />
          <line x1="166" y1="4" x2="166" y2="300" stroke="rgba(15,23,42,0.12)" stroke-width="1.2" />
          <line x1="2" y1="136" x2="174" y2="136" stroke="#94a3b8" stroke-width="1.2" />

          <!-- NIBE Badge -->
          <rect x="64" y="12" width="48" height="16" rx="3.5" fill="#0f172a" />
          <text x="88" y="24" text-anchor="middle" fill="#f8fafc" font-size="10" font-weight="800" letter-spacing="1.4">NIBE</text>

          <!-- Large, Crisp Nibe Display + Dial -->
          <rect x="18" y="34" width="140" height="66" rx="9" fill="#1e293b" stroke="#475569" stroke-width="1.5" />
          <rect x="24" y="40" width="96" height="54" rx="5" fill="#091322" stroke="#0ea5e9" stroke-width="1" />
          <text x="72" y="64" text-anchor="middle" fill="var(--sch-accent)" font-size="19" font-weight="800">${escapeHtml(fmt(tel.indoor_temp_s1, 1, "°C"))}</text>
          <text x="72" y="85" text-anchor="middle" fill="${(tel.degree_minutes !== null && tel.degree_minutes !== undefined && tel.degree_minutes_is_measured === false) ? "#94a3b8" : "#cbd5e1"}" font-size="13.5" font-weight="700">${escapeHtml((tel.degree_minutes !== null && tel.degree_minutes !== undefined && tel.degree_minutes_is_measured === false) ? `~${fmt(tel.degree_minutes, 0, " GM")}` : fmt(tel.degree_minutes, 0, " GM"))}</text>
          <!-- Rotary Dial -->
          <circle cx="139" cy="67" r="11.5" fill="#cbd5e1" stroke="#64748b" stroke-width="1.3" />
          <circle cx="139" cy="67" r="5" fill="#f8fafc" />

          <!-- Status LED + Model Name -->
          <rect x="76" y="106" width="24" height="5" rx="2.5" fill="${ledColor}" class="nibe-led-active" />
          <text x="88" y="128" text-anchor="middle" fill="#1e293b" font-size="12" font-weight="800">${modelLabel}</text>

          <!-- Cutaway Window (Compressor & Immersion Heater) -->
          <rect x="14" y="146" width="148" height="146" rx="10" fill="url(#nibeXrayGrad)" stroke="#334155" stroke-width="1.5" />
          <text x="88" y="164" text-anchor="middle" fill="#cbd5e1" font-size="12" font-weight="600">${escapeHtml(t("sch_compressor"))}</text>
          ${ptype === "air_water"
            ? `<rect x="22" y="171" width="132" height="48" rx="14" fill="#0b1220" stroke="#283750" stroke-width="1.3" stroke-dasharray="4 3" />
          <text x="88" y="200" text-anchor="middle" fill="#94a3b8" font-size="12.5" font-weight="700">${escapeHtml(t("sch_cpr_in_odu"))}</text>`
            : `<rect x="42" y="171" width="92" height="48" rx="14" fill="#0b1220" stroke="${cprColor}" stroke-width="2.5" />
          <text x="88" y="203" text-anchor="middle" fill="${cprColor}" font-size="20" font-weight="800">${escapeHtml(cprText)}</text>`}

          <rect x="22" y="229" width="132" height="52" rx="9" fill="#0b1220" stroke="${heaterKw > 0.1 ? "#ef4444" : "#283750"}" stroke-width="1.3" />
          <text x="88" y="247" text-anchor="middle" fill="#cbd5e1" font-size="11.5" font-weight="600">${escapeHtml(t("sch_aux_heater"))}</text>
          <text x="88" y="271" text-anchor="middle" fill="${heaterKw > 0.1 ? "#ef4444" : "#f8fafc"}" font-size="17" font-weight="800">${escapeHtml(fmt(heaterKw, 1, " kW"))}</text>
        </g>

        <!-- TOP RIGHT: Hot Water Tank -->
        <rect x="602" y="18" width="304" height="126" rx="16" fill="var(--sch-panel-2)" stroke="${isHwFlow ? "#f59e0b" : "var(--sch-stroke-dim)"}" stroke-width="1.8" filter="url(#softShadow)" />
        <text x="618" y="43" fill="#f59e0b" font-size="14.5" font-weight="700">${escapeHtml(t("sch_hotwater_tank"))}</text>
        <text x="618" y="77" fill="var(--sch-text)" font-size="26" font-weight="800">${escapeHtml(fmt(tel.hotwater_top, 1, " °C"))}</text>
        <text x="618" y="102" fill="var(--sch-text-dim)" font-size="14">BT6: <tspan fill="var(--sch-text-mid)" font-weight="700">${escapeHtml(fmt(tel.hotwater_charging, 1, " °C"))}</tspan></text>
        <text x="618" y="126" fill="#fbbf24" font-size="14" font-weight="700">${escapeHtml(
          NP.isHwControllable()
            ? `${hwModeName(hw.demand_mode || "normal")}${hw.target_temp_c ? ` → ${fmt(hw.target_temp_c, 0, "°C")}` : ""}`
            : t("hw_controlled_by_pump")
        )}</text>
        <rect x="838" y="34" width="46" height="94" rx="15" fill="url(#hwTankGrad)" opacity="0.92" stroke="#cbd5e1" stroke-width="1.5" />
        <path d="M 847 68 Q 861 61 875 68 T 847 81 T 875 94" fill="none" stroke="rgba(255,255,255,0.68)" stroke-width="2" />

        <!-- BOTTOM RIGHT: House Heating Emitters (Strict 2-Column Layout — ZERO Overlap!) -->
        <rect x="602" y="160" width="304" height="190" rx="16" fill="var(--sch-panel-2)" stroke="${isHeatingFlow ? "#fb923c" : "var(--sch-stroke-dim)"}" stroke-width="1.8" filter="url(#softShadow)" />
        <text x="618" y="186" fill="#fb923c" font-size="14.5" font-weight="700">${escapeHtml(emitterTitle)}</text>

        <!-- Left Text Column (x = 618..770) -->
        <text x="618" y="216" fill="var(--sch-text-dim)" font-size="13.5">${escapeHtml(t("sch_supply"))}: <tspan fill="var(--sch-text)" font-weight="800" font-size="18">${escapeHtml(fmt(tel.supply_temp_s1, 1, " °C"))}</tspan></text>
        <text x="618" y="244" fill="var(--sch-text-dim)" font-size="13.5">${escapeHtml(t("lbl_setpoint_short"))}: <tspan fill="var(--sch-text-mid)" font-weight="700" font-size="15.5">${escapeHtml(fmt(tel.calc_supply_s1, 1, " °C"))}</tspan></text>
        <text x="618" y="272" fill="var(--sch-text-dim)" font-size="13.5">${escapeHtml(t("sch_return"))}: <tspan fill="var(--sch-accent-2)" font-weight="800" font-size="18">${escapeHtml(fmt(tel.return_temp, 1, " °C"))}</tspan></text>
        ${s2LineSvg}
        <rect x="618" y="308" width="128" height="28" rx="8" fill="var(--sch-dt-bg)" stroke="var(--sch-dt-stroke)" />
        <text x="682" y="327" text-anchor="middle" fill="var(--sch-dt-text)" font-size="13" font-weight="800">VB ΔT ${escapeHtml(fmt(diag.vb_delta_t, 1, " K"))}</text>

        <!-- Dedicated Right Artwork Column (x = 796..894) -->
        ${buildEmitterArtworkSvg(emitterType, !isHw && isRunning)}
      </svg>`;
    document.getElementById("schematicContainer").innerHTML = svg;
  };
})();
