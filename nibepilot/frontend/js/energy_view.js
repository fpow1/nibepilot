/* NibePilot energy and cost windows (split from app.js in v1.9.22) */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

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

  NP.renderEnergyWindows = renderEnergyWindows;
})();
