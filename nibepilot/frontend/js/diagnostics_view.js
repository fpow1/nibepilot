/* NibePilot diagnostics tab and long-term history (split from app.js in v1.9.22) */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  function renderDiagnostics() {
    const { state, t, escapeHtml } = NP;
    const diag = (state.evaluation && state.evaluation.diagnostics) || {};
    const alerts = diag.alerts || [];

    const healthEl = document.getElementById("diagHealthGrid");
    if (healthEl && state.config) {
      const activeDefs = NP.getActiveEntityDefs ? NP.getActiveEntityDefs() : [];
      const mappedCnt = activeDefs.filter(([, ek]) => Boolean((state.config.entities[ek] || "").trim())).length;
      const vvai = (state.evaluation && state.evaluation.vv_ai) || {};
      const vvaiProf = vvai.profile_168 || [];
      const learnedSlots = vvaiProf.filter((v) => Number(v) > 0.2).length;
      const obsHours = Number(vvai.observed_hours ?? 0);
      const reqHours = Number(vvai.required_observed_hours ?? ((state.config.hotwater && Number(state.config.hotwater.vv_ai_cycle_weeks) === 2) ? 336 : 168));
      const warmupDone = vvai.warmup_complete !== false;
      const paritySub = Number(vvai.cycle_weeks) === 2
        ? (state.lang === "en"
            ? ` · ${vvai.active_week_parity === "even" ? "Even" : "Odd"} w${vvai.active_iso_week || ""}`
            : ` · ${vvai.active_week_parity === "even" ? "Jämn" : "Udda"} v.${vvai.active_iso_week || ""}`)
        : "";
      const tz = (state.config.location && state.config.location.time_zone) || state.haInfo.time_zone || "Europe/Stockholm";

      const verLabel = state.appVersion ? `v${state.appVersion}` : "";
      const locLabel = state.haInfo.location_name || state.haInfo.connection_mode || "Demo";
      const healthTiles = [
        {
          label: t("hlth_ha_conn"),
          val: state.haInfo.connected ? "Online" : "Simulator",
          sub: verLabel ? `${verLabel} · ${locLabel}` : locLabel,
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
          val: `${obsHours} / ${reqHours} h`,
          sub: state.lang === "en"
            ? `${warmupDone ? "Active" : "Learning"} · ${learnedSlots} draw h${paritySub}`
            : `${warmupDone ? "Aktiv" : "Samlar data"} · ${learnedSlots} tapptimmar${paritySub}`,
        },
      ];
      // v1.9.39: write governor summary for today (changes, reversals, held back).
      const gov = (state.evaluation && state.evaluation.governor) || null;
      if (gov && gov.today) {
        const isEn = state.lang === "en";
        const changes = Object.values(gov.today.changes || {}).reduce((a, b) => a + Number(b || 0), 0);
        const skipped = Object.values(gov.today.skipped || {}).reduce((a, b) => a + Number(b || 0), 0);
        const gate = gov.today.gate || {};
        const gateTotal = Object.values(gate).reduce((a, b) => a + Number(b || 0), 0);
        const gateNames = isEn
          ? { interval: "interval", alarm: "alarm", stale_sensor: "stale sensor", paused: "paused", cap: "cap", blocked: "blocked" }
          : { interval: "intervall", alarm: "larm", stale_sensor: "gammal givare", paused: "paus", cap: "tak", blocked: "spärr" };
        const gateTxt = Object.entries(gate)
          .filter(([, n]) => Number(n) > 0)
          .map(([k, n]) => `${gateNames[k] || k} ${n}`)
          .join(", ");
        const rules = gov.rules || {};
        const aggr = { active: isEn ? "Active" : "Aktiv", normal: "Normal", cautious: isEn ? "Cautious" : "Försiktig" }[rules.aggressiveness] || "";
        const frozen = Object.values(gov.systems || {}).some((sy) => sy && sy.frozen_until);
        healthTiles.push({
          label: isEn ? "Write governor today" : "Skrivvakt i dag",
          val: isEn ? `${changes} changes` : `${changes} ändringar`,
          sub: [
            aggr,
            isEn ? `${Number(gov.today.reversals || 0)} reversals` : `${Number(gov.today.reversals || 0)} vändningar`,
            isEn ? `${skipped} held back` : `${skipped} spärrade`,
            gateTotal ? (isEn ? `pump waited: ${gateTxt}` : `pumpen väntade: ${gateTxt}`) : "",
            gov.damping_active ? (isEn ? "start damping on" : "startdämpning på") : "",
            frozen ? (isEn ? "hunting guard active" : "pendlingsvakt aktiv") : "",
          ].filter(Boolean).join(" · "),
        });
      }
      // v1.9.46 (#85): show the active heater guard threshold or resting state.
      const hgDiag = ((state.evaluation && state.evaluation.combined) || {}).heater_guard || null;
      if (hgDiag && hgDiag.enabled) {
        const isEn = state.lang === "en";
        healthTiles.push({
          label: isEn ? "Heater guard" : "Elpatronvakt",
          val: hgDiag.resting
            ? (isEn ? "Resting" : "Vilar")
            : (hgDiag.floor_dm !== null && hgDiag.floor_dm !== undefined ? `${isEn ? "DM" : "GM"} ${Math.round(Number(hgDiag.floor_dm))}` : "—"),
          sub: (isEn ? hgDiag.summary_en : hgDiag.summary_sv) || "",
        });
      }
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
      healthEl.classList.toggle("health-grid-6", healthTiles.length === 6);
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

    // P1-6: config_warnings from bootstrap / live state.
    // v1.9.43 (#82/#80): writes the pump did not take and changes made by
    // someone else get their own card; the config card only holds what
    // was found when the configuration was loaded or saved.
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
    const writeWarnings = [...foreignWarnings.filter(Boolean), ...verifyWarnings.filter(Boolean)];
    const writeCard = document.getElementById("writeWarningsCard");
    const writeEl = document.getElementById("writeWarningsList");
    if (writeCard && writeEl) {
      writeCard.hidden = !writeWarnings.length;
      writeEl.innerHTML = writeWarnings
        .map((w) => `<div class="alert-item alert-warning">${escapeHtml(String(w))}</div>`)
        .join("");
    }
    const warnEl = document.getElementById("configWarningsList");
    if (warnEl) {
      const warnings = state.configWarnings || [];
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
      if (flt === "control") return ["control", "simulation", "price", "weather", "indoor", "heater"].includes(cat);
      if (flt === "hotwater") return cat === "hotwater";
      if (flt === "system") return ["config", "mode", "safety", "manual"].includes(cat);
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
    if (legEl && !days.length) {
      legEl.innerHTML = "";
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

  NP.renderDiagnostics = renderDiagnostics;
  NP.renderDailyHistorySection = renderDailyHistorySection;
})();
