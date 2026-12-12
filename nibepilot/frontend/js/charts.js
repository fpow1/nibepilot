/* NibePilot Interactive HTML5 Canvas Charts (Heating Curve, 36h Schedule, 168h VV-AI & 24h History) */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  // v1.9.16: 24-hour clock in both languages (sv-SE / en-GB), never AM/PM.
  function fmtTime(ts) {
    const loc = NP.state && NP.state.lang === "en" ? "en-GB" : "sv-SE";
    return new Date(ts * 1000).toLocaleTimeString(loc, { hour: "2-digit", minute: "2-digit" });
  }
  // How many x labels fit without overlapping (labelPx = label width + gap).
  function xLabelCount(cw, wanted, labelPx) {
    return Math.max(2, Math.min(wanted, Math.floor(cw / labelPx)));
  }

  function prepareCanvas(canvas) {
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(300, rect.width);
    const h = Math.max(200, rect.height);
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    return { ctx, w, h };
  }

  NP.drawCurvePreviewChart = function drawCurvePreviewChart() {
    const { state, nibeSupplyAtOutdoor } = NP;
    const canvas = document.getElementById("curvePreviewCanvas");
    if (!canvas || canvas.offsetParent === null || !state.config) return;
    const { ctx, w, h } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, w, h);

    const ps = state.config.pump_settings || {};
    const slope = Number(ps.heat_curve_s1 ?? 7);
    const baseOff = Number(ps.base_offset_s1 ?? 0);
    const activeOff = Number(
      (state.evaluation && state.evaluation.combined && state.evaluation.combined.offset_s1) ?? baseOff
    );
    const stopHeatC = Number(ps.stop_heating_outdoor_c ?? 17);
    const minSup = Number(ps.min_supply_s1_c ?? 20);
    const maxSup = Number(ps.max_supply_s1_c ?? 55);

    const pad = { l: 44, r: 22, t: 18, b: 30 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    const maxOut = 22;
    const minOut = -25;
    const minY = 15;
    const maxY = 62;

    const xForOut = (outC) => pad.l + ((maxOut - outC) / (maxOut - minOut)) * cw;
    const yForSup = (supC) => pad.t + ((maxY - supC) / (maxY - minY)) * ch;

    const muted = state.theme === "light" ? "#6e6e73" : "#8e96a8";
    const gridCol = state.theme === "light" ? "rgba(0,0,0,0.06)" : "rgba(255,255,255,0.07)";

    const stopX = Math.max(pad.l, Math.min(w - pad.r, xForOut(stopHeatC)));
    if (stopX > pad.l) {
      ctx.fillStyle = "rgba(48, 209, 88, 0.11)";
      ctx.fillRect(pad.l, pad.t, stopX - pad.l, ch);
      ctx.strokeStyle = "#30d158";
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(stopX, pad.t);
      ctx.lineTo(stopX, pad.t + ch);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    ctx.strokeStyle = gridCol;
    ctx.lineWidth = 1;
    [20, 30, 40, 50, 60].forEach((sv) => {
      const y = yForSup(sv);
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();
      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      ctx.fillText(`${sv}°`, 8, y + 4);
    });

    [20, 10, 0, -10, -20].forEach((ov) => {
      const x = xForOut(ov);
      ctx.beginPath();
      ctx.moveTo(x, pad.t);
      ctx.lineTo(x, pad.t + ch);
      ctx.stroke();
      ctx.fillStyle = muted;
      ctx.fillText(`${ov > 0 ? "+" : ""}${ov}°C`, x - 14, h - 8);
    });

    if (Math.abs(activeOff - baseOff) >= 0.1) {
      ctx.strokeStyle = "#ff9f0a";
      ctx.lineWidth = 2.2;
      ctx.setLineDash([6, 4]);
      ctx.beginPath();
      for (let outC = maxOut; outC >= minOut; outC -= 1) {
        const sup = outC >= stopHeatC ? minSup : nibeSupplyAtOutdoor(outC, slope, activeOff, minSup, maxSup);
        const x = xForOut(outC);
        const y = yForSup(sup);
        if (outC === maxOut) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
      ctx.setLineDash([]);
    }

    ctx.strokeStyle = "#0a84ff";
    ctx.lineWidth = 3;
    ctx.beginPath();
    for (let outC = maxOut; outC >= minOut; outC -= 1) {
      const sup = outC >= stopHeatC ? minSup : nibeSupplyAtOutdoor(outC, slope, baseOff, minSup, maxSup);
      const x = xForOut(outC);
      const y = yForSup(sup);
      if (outC === maxOut) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();

    const outNow = state.telemetry && state.telemetry.outdoor_temp;
    if (outNow !== null && outNow !== undefined) {
      const supNow =
        Number(outNow) >= stopHeatC
          ? minSup
          : nibeSupplyAtOutdoor(Number(outNow), slope, activeOff, minSup, maxSup);
      const px = xForOut(Number(outNow));
      const py = yForSup(supNow);
      ctx.fillStyle = "rgba(10, 132, 255, 0.25)";
      ctx.beginPath();
      ctx.arc(px, py, 10, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#0a84ff";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(px, py, 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }

    const tip = document.getElementById("curvePreviewTooltip");
    canvas.onmousemove = (ev) => {
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      if (mx < pad.l || mx > w - pad.r) {
        tip.style.display = "none";
        return;
      }
      const outC = maxOut - ((mx - pad.l) / cw) * (maxOut - minOut);
      const stopped = outC >= stopHeatC;
      const baseSup = stopped ? minSup : nibeSupplyAtOutdoor(outC, slope, baseOff, minSup, maxSup);
      const actSup = stopped ? minSup : nibeSupplyAtOutdoor(outC, slope, activeOff, minSup, maxSup);
      const isEn = state.lang === "en";
      tip.innerHTML =
        `<strong>${isEn ? "Outdoor" : "Utetemp"}: ${outC >= 0 ? "+" : ""}${outC.toFixed(1)} °C</strong><br/>` +
        (stopped
          ? `🌿 <strong>${isEn ? "Heating OFF" : "Värme avstängd"}</strong> (≥ ${stopHeatC}°C)`
          : `🔵 ${isEn ? "Base supply" : "Grundframledning"}: <strong>${baseSup.toFixed(1)} °C</strong> (${slope}, ${baseOff >= 0 ? "+" : ""}${baseOff})<br/>` +
            `🟠 ${isEn ? "Active supply" : "Aktiv framledning"}: <strong>${actSup.toFixed(1)} °C</strong>`);
      tip.style.display = "block";
      tip.style.left = `${Math.min(w - 235, mx + 12)}px`;
      tip.style.top = "16px";
    };
    canvas.onmouseleave = () => {
      tip.style.display = "none";
    };
  };

  function drawScheduleNowLine(ctx, sched, pad, cw, ch, theme, lang) {
    if (!sched || !sched.length) return;
    const nowSec = Date.now() / 1000;
    const slotBounds = sched.map((s, idx) => {
      const start = Number(s.ts || 0);
      let end = Number(s.end_ts || 0);
      if (end <= start) {
        if (idx + 1 < sched.length && Number(sched[idx + 1].ts || 0) > start) {
          end = Number(sched[idx + 1].ts);
        } else if (idx > 0 && Number(sched[idx - 1].ts || 0) < start) {
          end = start + (start - Number(sched[idx - 1].ts));
        } else {
          end = start + 3600;
        }
      }
      return { start, end };
    });
    const firstStart = slotBounds[0].start;
    const lastEnd = slotBounds[slotBounds.length - 1].end;
    if (nowSec < firstStart || nowSec > lastEnd) return;

    let hitIdx = slotBounds.length - 1;
    let frac = 1;
    for (let i = 0; i < slotBounds.length; i++) {
      const b = slotBounds[i];
      if (nowSec <= b.end) {
        hitIdx = i;
        frac = Math.max(0, Math.min(1, (nowSec - b.start) / Math.max(1, b.end - b.start)));
        break;
      }
    }
    const xNow = pad.l + ((hitIdx + frac) / sched.length) * cw;
    const isLight = theme === "light";

    // Subtle past tint left of current time
    if (xNow > pad.l + 1) {
      ctx.fillStyle = isLight ? "rgba(0, 0, 0, 0.035)" : "rgba(0, 0, 0, 0.14)";
      ctx.fillRect(pad.l, pad.t, xNow - pad.l, ch);
    }

    // Crisp vertical dashed marker line
    ctx.save();
    ctx.strokeStyle = isLight ? "#0a84ff" : "rgba(255, 255, 255, 0.88)";
    ctx.lineWidth = 1.8;
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(xNow, pad.t);
    ctx.lineTo(xNow, pad.t + ch);
    ctx.stroke();
    ctx.setLineDash([]);

    // Small rounded "Nu HH:MM" badge clamped inside chart bounds
    const timeStr = fmtTime(nowSec);
    const label = `${lang === "en" ? "Now" : "Nu"} ${timeStr}`;
    ctx.font = "600 10.5px sans-serif";
    const textW = ctx.measureText(label).width;
    const badgeW = Math.ceil(textW + 12);
    const badgeH = 17;
    const badgeX = Math.max(pad.l + 2, Math.min(pad.l + cw - badgeW - 2, xNow - badgeW / 2));
    const badgeY = Math.max(2, pad.t - badgeH - 2);
    const r = 5;

    ctx.beginPath();
    ctx.moveTo(badgeX + r, badgeY);
    ctx.lineTo(badgeX + badgeW - r, badgeY);
    ctx.arcTo(badgeX + badgeW, badgeY, badgeX + badgeW, badgeY + r, r);
    ctx.lineTo(badgeX + badgeW, badgeY + badgeH - r);
    ctx.arcTo(badgeX + badgeW, badgeY + badgeH, badgeX + badgeW - r, badgeY + badgeH, r);
    ctx.lineTo(badgeX + r, badgeY + badgeH);
    ctx.arcTo(badgeX, badgeY + badgeH, badgeX, badgeY + badgeH - r, r);
    ctx.lineTo(badgeX, badgeY + r);
    ctx.arcTo(badgeX, badgeY, badgeX + r, badgeY, r);
    ctx.closePath();
    ctx.fillStyle = isLight ? "#0a84ff" : "rgba(255, 255, 255, 0.92)";
    ctx.fill();

    ctx.fillStyle = isLight ? "#ffffff" : "#111318";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label, badgeX + badgeW / 2, badgeY + badgeH / 2 + 0.5);
    ctx.restore();
  }

  NP.drawScheduleChart = function drawScheduleChart() {
    const { state, fmt, hwModeName, escapeHtml } = NP;
    const canvas = document.getElementById("scheduleCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const sched = (state.evaluation && state.evaluation.schedule) || [];
    const { ctx, w, h } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, w, h);
    if (!sched.length) return;

    const pad = { l: 52, r: 58, t: 24, b: 30 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    // P3-13: missing data stays null — never silently plotted as 0.
    // P3-12: price_unknown slots (fabricated 0.85 kr/kWh) are marked.
    const { t } = NP;
    const priceOf = (s) => (s.price === null || s.price === undefined ? null : Number(s.price));
    const offsetOf = (s) => (s.planned_offset_s1 === null || s.planned_offset_s1 === undefined ? null : Number(s.planned_offset_s1));
    const prices = sched.map(priceOf).filter((v) => v !== null && Number.isFinite(v));
    const maxP = Math.max(1.2, ...prices) * 1.15;
    const offsets = sched.map(offsetOf).filter((v) => v !== null && Number.isFinite(v));
    const minY2 = Math.min(-2, ...offsets) - 0.5;
    const maxY2 = Math.max(2, ...offsets) + 0.5;

    const muted = state.theme === "light" ? "#6e6e73" : "#8e96a8";
    const gridCol = state.theme === "light" ? "rgba(0,0,0,0.06)" : "rgba(255,255,255,0.07)";

    ctx.strokeStyle = gridCol;
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (ch * i) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();

      const pVal = maxP * (1 - i / 4);
      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      ctx.fillText(`${pVal.toFixed(2)} kr`, 4, y + 4);

      const tVal = maxY2 - ((maxY2 - minY2) * i) / 4;
      ctx.fillText(`${tVal >= 0 ? "+" : ""}${tVal.toFixed(1)}`, w - pad.r + 6, y + 4);
    }

    const barW = Math.max(2, cw / sched.length - 1.2);
    sched.forEach((s, idx) => {
      const x = pad.l + (idx / sched.length) * cw;
      const pv = priceOf(s);
      const unknown = s.price_unknown === true || pv === null;
      if (unknown) {
        // Price-unknown hour: flat grey marker, never a fabricated bar.
        ctx.fillStyle = "rgba(142, 150, 168, 0.45)";
        ctx.fillRect(x, pad.t + ch - 3, barW, 3);
        ctx.setLineDash([2, 2]);
        ctx.strokeStyle = "rgba(142, 150, 168, 0.7)";
        ctx.strokeRect(x + 0.5, pad.t + 0.5, barW - 1, ch - 1);
        ctx.setLineDash([]);
      } else {
        const barH = (pv / maxP) * ch;
        const y = pad.t + ch - barH;
        ctx.fillStyle =
          s.price_level === "cheap"
            ? "rgba(48, 209, 88, 0.45)"
            : s.price_level === "expensive"
            ? "rgba(255, 69, 58, 0.48)"
            : "rgba(10, 132, 255, 0.25)";
        ctx.fillRect(x, y, barW, barH);
      }

      if (idx % Math.max(1, Math.ceil(sched.length / xLabelCount(cw, 8, 58))) === 0) {
        const lbl = fmtTime(s.ts);
        ctx.fillStyle = muted;
        ctx.fillText(lbl, x, h - 8);
      }
    });

    const yFor2 = (v) => pad.t + ((maxY2 - v) / (maxY2 - minY2)) * ch;

    // Right axis is dedicated exclusively to Curve Offset S1 (K) — outdoor temp & HW mode shown cleanly in tooltip
    ctx.strokeStyle = "#ff9f0a";
    ctx.lineWidth = 2.8;
    ctx.beginPath();
    let offStarted = false;
    sched.forEach((s, idx) => {
      const ov = offsetOf(s);
      if (ov === null || !Number.isFinite(ov)) {
        offStarted = false;
        return;
      }
      const x = pad.l + (idx / sched.length) * cw;
      const xNext = pad.l + ((idx + 1) / sched.length) * cw;
      const y = yFor2(ov);
      if (!offStarted) {
        ctx.moveTo(x, y);
        offStarted = true;
      } else {
        ctx.lineTo(x, y);
      }
      ctx.lineTo(xNext, y);
    });
    ctx.stroke();

    drawScheduleNowLine(ctx, sched, pad, cw, ch, state.theme, state.lang);

    const tip = document.getElementById("scheduleTooltip");
    canvas.onmousemove = (ev) => {
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      if (mx < pad.l || mx > w - pad.r) {
        tip.style.display = "none";
        return;
      }
      const idx = Math.min(sched.length - 1, Math.max(0, Math.floor(((mx - pad.l) / cw) * sched.length)));
      const item = sched[idx];
      const tm = fmtTime(item.ts);
      const hwText = `${hwModeName(item.hw_mode_code)}${item.hw_target_temp > 0 ? ` (${fmt(item.hw_target_temp, 0)}°C)` : ""}`;
      const pv = priceOf(item);
      const unknown = item.price_unknown === true || pv === null;
      const offV = offsetOf(item);
      tip.innerHTML =
        `<strong>${escapeHtml(tm)}</strong> (${escapeHtml(item.heat_price_level || "NORMAL")})<br/>` +
        (unknown
          ? `⚡ ${escapeHtml(t("sched_price_unknown"))}<br/>`
          : `⚡ ${fmt(pv, 2)} kr/kWh<br/>`) +
        `🔥 Kurva S1: ${offV === null ? "—" : `${offV >= 0 ? "+" : ""}${fmt(offV, 1)} K`}<br/>` +
        `🚿 VV: <strong>${escapeHtml(hwText)}</strong><br/>` +
        `🌡 Ute: ${fmt(item.outdoor_forecast, 1)} °C`;
      tip.style.display = "block";
      tip.style.left = `${Math.min(w - 225, mx + 12)}px`;
      tip.style.top = "20px";
    };
    canvas.onmouseleave = () => {
      tip.style.display = "none";
    };
  };

  NP.drawVvAiChart = function drawVvAiChart() {
    const { state, fmt, hwModeName, escapeHtml } = NP;
    const canvas = document.getElementById("vvAiCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const vvai = (state.evaluation && state.evaluation.vv_ai) || {};
    const wk = vvai.weekly_chart || [];
    const { ctx, w, h } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, w, h);
    if (!wk.length) return;

    const vis = state.vvAiSeries || {
      cheap_selected: true,
      plan_temp_c: true,
      profile_drop_c: true,
      mode: true,
      rel_price: true,
    };

    const pad = { l: 46, r: 46, t: 20, b: 30 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;
    const maxTemp = 65.0;
    const maxDrop = Math.max(8.0, ...wk.map((x) => Number(x.profile_drop_c || 0))) * 1.15;

    const muted = state.theme === "light" ? "#6e6e73" : "#8e96a8";
    const gridCol = state.theme === "light" ? "rgba(0,0,0,0.06)" : "rgba(255,255,255,0.07)";

    ctx.strokeStyle = gridCol;
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (ch * i) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();

      const tv = maxTemp * (1 - i / 4);
      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      ctx.fillText(`${tv.toFixed(0)}°C`, 6, y + 4);

      const dv = maxDrop * (1 - i / 4);
      ctx.fillText(`-${dv.toFixed(1)}°`, w - pad.r + 5, y + 4);
    }

    // P3-17: weekday names from Intl, not hardcoded Swedish/English lists.
    // 2026-01-05 is a Monday; the weekly chart always starts on Monday.
    const _monday = new Date(2026, 0, 5);
    const _locale = state.lang === "en" ? "en-GB" : "sv-SE";
    const dayNames = Array.from({ length: 7 }, (_, d) => {
      const dt = new Date(_monday);
      dt.setDate(_monday.getDate() + d);
      return dt.toLocaleDateString(_locale, { weekday: "short" });
    });

    const slotW = cw / 168;

    for (let d = 0; d < 7; d++) {
      const x = pad.l + d * 24 * slotW;
      ctx.strokeStyle = gridCol;
      ctx.beginPath();
      ctx.moveTo(x, pad.t);
      ctx.lineTo(x, pad.t + ch);
      ctx.stroke();
      ctx.fillStyle = muted;
      ctx.fillText(dayNames[d], x + 8 * slotW, h - 8);
    }

    // Layers 1 & 2: Planned target bars (amber) + Cheapest selected slots (green)
    wk.forEach((pt, i) => {
      const x = pad.l + i * slotW;
      if (pt.plan_temp_c > 0) {
        if (pt.cheap_selected && vis.cheap_selected) {
          const bh = (pt.plan_temp_c / maxTemp) * ch;
          ctx.fillStyle = "rgba(48, 209, 88, 0.65)";
          ctx.fillRect(x, pad.t + ch - bh, Math.max(1.5, slotW - 0.5), bh);
        } else if (!pt.cheap_selected && vis.plan_temp_c) {
          const bh = (pt.plan_temp_c / maxTemp) * ch;
          ctx.fillStyle = "rgba(255, 159, 10, 0.30)";
          ctx.fillRect(x, pad.t + ch - bh, Math.max(1.5, slotW - 0.5), bh);
        }
      }
    });

    // Layer 5: Relative weekly electricity price (dashed cyan curve, 0..1 scaled)
    if (vis.rel_price) {
      ctx.strokeStyle = "#64d2ff";
      ctx.lineWidth = 1.6;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      let startedPrice = false;
      wk.forEach((pt, i) => {
        if (pt.rel_price === null || pt.rel_price === undefined) return;
        const x = pad.l + (i + 0.5) * slotW;
        const y = pad.t + ch - Math.max(0, Math.min(1, Number(pt.rel_price))) * (ch * 0.85);
        if (!startedPrice) {
          ctx.moveTo(x, y);
          startedPrice = true;
        } else {
          ctx.lineTo(x, y);
        }
      });
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // Layer 4: VV-läge (0-3 stepped purple line)
    if (vis.mode) {
      ctx.strokeStyle = "#bf5af2";
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      wk.forEach((pt, i) => {
        const x = pad.l + i * slotW;
        const xNext = pad.l + (i + 1) * slotW;
        const mVal = Math.max(0, Math.min(3, Number(pt.mode || 0)));
        const y = pad.t + ch - (mVal / 3.0) * (ch * 0.68);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
        ctx.lineTo(xNext, y);
      });
      ctx.stroke();
    }

    // Layer 3: Learned BT6 usage profile (smooth blue curve)
    if (vis.profile_drop_c) {
      ctx.strokeStyle = "#0a84ff";
      ctx.lineWidth = 2.3;
      ctx.beginPath();
      wk.forEach((pt, i) => {
        const x = pad.l + (i + 0.5) * slotW;
        const y = pad.t + ch - (Number(pt.profile_drop_c || 0) / maxDrop) * ch;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
    }

    const curHow = Number(vvai.current_hour_of_week ?? 0);
    const nowX = pad.l + (curHow + 0.5) * slotW;
    ctx.strokeStyle = "#ff453a";
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(nowX, pad.t);
    ctx.lineTo(nowX, pad.t + ch);
    ctx.stroke();

    const tip = document.getElementById("vvAiTooltip");
    canvas.onmousemove = (ev) => {
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      if (mx < pad.l || mx > w - pad.r) {
        tip.style.display = "none";
        return;
      }
      const idx = Math.min(167, Math.max(0, Math.floor(((mx - pad.l) / cw) * 168)));
      const pt = wk[idx];
      const dName = dayNames[Math.floor(idx / 24)];
      const hr = String(idx % 24).padStart(2, "0") + ":00";
      const relStr = pt.rel_price !== null && pt.rel_price !== undefined ? ` (${Math.round(pt.rel_price * 100)}%)` : "";
      tip.innerHTML =
        `<strong>${escapeHtml(dName)} ${hr}</strong><br/>` +
        `🚿 BT6: -${fmt(pt.profile_drop_c, 1)} °C<br/>` +
        `🎯 VV-AI: <strong>${escapeHtml(hwModeName(pt.mode))}</strong>${pt.plan_temp_c > 0 ? ` (${fmt(pt.plan_temp_c, 0)}°C)` : ""}<br/>` +
        (pt.cheap_selected ? `✅ <strong>${state.lang === "en" ? "Cheapest charge slot" : "Vald billigaste laddtimme"}</strong><br/>` : "") +
        (pt.price !== null ? `⚡ ${fmt(pt.price, 2)} kr/kWh${escapeHtml(relStr)}` : "");
      tip.style.display = "block";
      tip.style.left = `${Math.min(w - 235, mx + 12)}px`;
      tip.style.top = "20px";
    };
    canvas.onmouseleave = () => {
      tip.style.display = "none";
    };
  };

  NP.drawHistoryChart = function drawHistoryChart() {
    const { state, fmt, escapeHtml } = NP;
    const canvas = document.getElementById("historyCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const hist = state.history || [];
    const { ctx, w, h } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, w, h);
    if (hist.length < 2) return;

    const vis = state.historySeries || {
      supply_temp_s1: true,
      calc_supply_s1: true,
      return_temp: true,
      degree_minutes: true,
      outdoor_temp: false,
      offset_s1: false,
      heater_power: true,
    };

    const pad = { l: 46, r: 48, t: 20, b: 30 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    // P3-14: time-based x-axis (not index-based) so gaps in sampling show
    // as real time gaps instead of being compressed away.
    const t0 = Number(hist[0].ts || 0);
    const t1 = Number(hist[hist.length - 1].ts || 0);
    const tSpan = Math.max(1, t1 - t0);
    const xForTs = (ts) => pad.l + ((Number(ts || 0) - t0) / tSpan) * cw;
    const nearestIdxByTs = (ts) => {
      let lo = 0;
      let hi = hist.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (Number(hist[mid].ts || 0) < ts) lo = mid + 1;
        else hi = mid;
      }
      if (lo > 0 && Math.abs(Number(hist[lo - 1].ts || 0) - ts) < Math.abs(Number(hist[lo].ts || 0) - ts)) return lo - 1;
      return lo;
    };

    const temps = [];
    hist.forEach((p) => {
      if (vis.supply_temp_s1 && p.supply_temp_s1 !== null && p.supply_temp_s1 !== undefined) temps.push(Number(p.supply_temp_s1));
      if (vis.calc_supply_s1 && p.calc_supply_s1 !== null && p.calc_supply_s1 !== undefined) temps.push(Number(p.calc_supply_s1));
      if (vis.return_temp && p.return_temp !== null && p.return_temp !== undefined) temps.push(Number(p.return_temp));
      if (vis.outdoor_temp && p.outdoor_temp !== null && p.outdoor_temp !== undefined) temps.push(Number(p.outdoor_temp));
    });
    const minT = temps.length ? Math.floor(Math.min(...temps) - 2) : -5;
    const maxT = temps.length ? Math.ceil(Math.max(...temps) + 3) : 50;

    const dms = hist
      .filter((p) => p.degree_minutes !== null && p.degree_minutes !== undefined && Number.isFinite(Number(p.degree_minutes)))
      .map((p) => Number(p.degree_minutes));
    const minDm = (dms.length ? Math.min(-450, ...dms) : -450) - 30;
    const maxDm = (dms.length ? Math.max(50, ...dms) : 50) + 20;

    const offs = hist
      .filter((p) => p.offset_s1 !== null && p.offset_s1 !== undefined && Number.isFinite(Number(p.offset_s1)))
      .map((p) => Number(p.offset_s1));
    const minOff = (offs.length ? Math.min(-4, ...offs) : -4) - 0.5;
    const maxOff = (offs.length ? Math.max(4, ...offs) : 4) + 0.5;

    const muted = state.theme === "light" ? "#6e6e73" : "#8e96a8";
    const gridCol = state.theme === "light" ? "rgba(0,0,0,0.06)" : "rgba(255,255,255,0.07)";

    ctx.strokeStyle = gridCol;
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (ch * i) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();

      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      const tv = maxT - ((maxT - minT) * i) / 4;
      ctx.fillText(`${tv.toFixed(0)}°`, 8, y + 4);

      if (vis.degree_minutes || !vis.offset_s1) {
        const dv = maxDm - ((maxDm - minDm) * i) / 4;
        ctx.fillText(`${dv.toFixed(0)}`, w - pad.r + 6, y + 4);
      } else {
        const ov = maxOff - ((maxOff - minOff) * i) / 4;
        ctx.fillText(`${ov >= 0 ? "+" : ""}${ov.toFixed(1)}K`, w - pad.r + 4, y + 4);
      }
    }

    const drawSeries = (key, color, minV, maxV, width = 2, dashed = false) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.setLineDash(dashed ? [5, 4] : []);
      ctx.beginPath();
      let started = false;
      hist.forEach((p) => {
        if (p[key] === null || p[key] === undefined || !Number.isFinite(Number(p[key]))) {
          started = false;
          return;
        }
        const x = xForTs(p.ts);
        const y = pad.t + ((maxV - Number(p[key])) / Math.max(1e-6, maxV - minV)) * ch;
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
      });
      ctx.stroke();
      ctx.setLineDash([]);
    };

    if (vis.degree_minutes) drawSeries("degree_minutes", "rgba(191, 90, 242, 0.8)", minDm, maxDm, 1.8, false);
    if (vis.offset_s1) drawSeries("offset_s1", "#ffd60a", minOff, maxOff, 2.0, false);
    if (vis.outdoor_temp) drawSeries("outdoor_temp", "#64d2ff", minT, maxT, 1.8, true);
    if (vis.return_temp) drawSeries("return_temp", "#0a84ff", minT, maxT, 2.0, false);
    if (vis.calc_supply_s1) drawSeries("calc_supply_s1", "#ff9f0a", minT, maxT, 2.2, false);
    if (vis.supply_temp_s1) drawSeries("supply_temp_s1", "#30d158", minT, maxT, 2.5, false);

    // P1-3/E1: heater_power as a selectable series. Own kW scale drawn as
    // a red area along the bottom (max 28% of chart height) so it
    // never collides with the °C / GM / K axes. Straight line segments
    // between samples — not a stepped area (P3-9, review).
    // v1.9.16: an aux heater that never ran in the window is not drawn
    // (a flat red line at 0 only adds noise).
    const heaterKws = hist
      .filter((p) => p.heater_power !== null && p.heater_power !== undefined && Number.isFinite(Number(p.heater_power)))
      .map((p) => Number(p.heater_power));
    if (vis.heater_power && heaterKws.some((kw) => kw > 0.05)) {
      const kws = heaterKws;
      const maxKw = Math.max(3, Math.ceil(Math.max(0, ...kws)));
      const areaH = ch * 0.28;
      const yKw = (kw) => pad.t + ch - (Math.max(0, kw) / maxKw) * areaH;
      ctx.beginPath();
      let started = false;
      let lastX = pad.l;
      hist.forEach((p) => {
        if (p.heater_power === null || p.heater_power === undefined || !Number.isFinite(Number(p.heater_power))) {
          started = false;
          return;
        }
        const x = xForTs(p.ts);
        const y = yKw(Number(p.heater_power));
        if (!started) {
          ctx.moveTo(x, pad.t + ch);
          ctx.lineTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
        lastX = x;
      });
      if (started) {
        ctx.lineTo(lastX, pad.t + ch);
        ctx.closePath();
        ctx.fillStyle = "rgba(255, 69, 58, 0.18)";
        ctx.fill();
      }
      ctx.strokeStyle = "#ff453a";
      ctx.lineWidth = 2;
      ctx.beginPath();
      started = false;
      hist.forEach((p) => {
        if (p.heater_power === null || p.heater_power === undefined || !Number.isFinite(Number(p.heater_power))) {
          started = false;
          return;
        }
        const x = xForTs(p.ts);
        const y = yKw(Number(p.heater_power));
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
      });
      ctx.stroke();
      // P3-9 (review): the "max X kW" scale label is only drawn when
      // there is heater data at all — with no data it used to claim
      // "max 3 kW" over an empty area (maxKw defaults to 3).
      if (kws.length > 0) {
        ctx.fillStyle = "#ff453a";
        ctx.font = "11px sans-serif";
        ctx.fillText(`⚡ max ${maxKw} kW`, pad.l + 4, pad.t + ch - areaH - 4);
      }
    }

    const multiDay = Number(state.historyHours || 24) > 24;
    const histLabels = xLabelCount(cw, 6, multiDay ? 86 : 58);
    for (let i = 0; i <= histLabels; i++) {
      const ts = t0 + ((t1 - t0) * i) / histLabels;
      const x = xForTs(ts);
      const dObj = new Date(ts * 1000);
      const lbl = multiDay
        ? dObj.toLocaleDateString(state.lang === "en" ? "en-GB" : "sv-SE", { weekday: "short" }) +
          " " +
          fmtTime(ts)
        : fmtTime(ts);
      ctx.fillStyle = muted;
      ctx.fillText(lbl, x - (multiDay ? 22 : 14), h - 8);
    }

    const tip = document.getElementById("historyTooltip");
    canvas.onmousemove = (ev) => {
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      if (mx < pad.l || mx > w - pad.r) {
        tip.style.display = "none";
        return;
      }
      const tsAt = t0 + ((mx - pad.l) / cw) * tSpan;
      const idx = nearestIdxByTs(tsAt);
      const p = hist[idx];
      const tm = fmtTime(p.ts);
      const offStr = p.offset_s1 !== null && p.offset_s1 !== undefined ? `${Number(p.offset_s1) >= 0 ? "+" : ""}${fmt(p.offset_s1, 1)} K` : "—";
      // P3-16: tooltip shows only the series that are currently enabled.
      const lines = [`<strong>${escapeHtml(tm)}</strong>`];
      if (vis.supply_temp_s1) lines.push(`🟢 Fram: ${fmt(p.supply_temp_s1, 1)} °C`);
      if (vis.calc_supply_s1) lines.push(`🟠 Börv: ${fmt(p.calc_supply_s1, 1)} °C`);
      if (vis.return_temp) lines.push(`🔵 Retur: ${fmt(p.return_temp, 1)} °C`);
      if (vis.outdoor_temp) lines.push(`❄️ Ute: ${fmt(p.outdoor_temp, 1)} °C`);
      if (vis.degree_minutes) lines.push(`🟣 GM: ${fmt(p.degree_minutes, 0)}`);
      if (vis.offset_s1) lines.push(`🟡 Kurva: ${escapeHtml(offStr)}`);
      if (vis.heater_power) {
        lines.push(
          `🔴 Elpatron: ${p.heater_power !== null && p.heater_power !== undefined ? `${fmt(p.heater_power, 1)} kW` : "—"}`
        );
      }
      tip.innerHTML = lines.join("<br/>");
      tip.style.display = "block";
      tip.style.left = `${Math.min(w - 225, mx + 12)}px`;
      tip.style.top = "20px";
    };
    canvas.onmouseleave = () => {
      tip.style.display = "none";
    };
  };

  NP.drawIndoorChart = function drawIndoorChart() {
    const { state, fmt, escapeHtml } = NP;
    const canvas = document.getElementById("indoorChartCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const hist = state.history || [];
    const { ctx, w, h } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, w, h);
    if (hist.length < 2) return;

    const target = Number((state.evaluation && state.evaluation.indoor && state.evaluation.indoor.target_s1) ?? (state.config && state.config.indoor && state.config.indoor.target_s1) ?? 21.0);
    const pad = { l: 44, r: 44, t: 24, b: 30 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    // P3-14: time-based x-axis (see drawHistoryChart).
    const t0 = Number(hist[0].ts || 0);
    const t1 = Number(hist[hist.length - 1].ts || 0);
    const tSpan = Math.max(1, t1 - t0);
    const xForTs = (ts) => pad.l + ((Number(ts || 0) - t0) / tSpan) * cw;
    const nearestIdxByTs = (ts) => {
      let lo = 0;
      let hi = hist.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (Number(hist[mid].ts || 0) < ts) lo = mid + 1;
        else hi = mid;
      }
      if (lo > 0 && Math.abs(Number(hist[lo - 1].ts || 0) - ts) < Math.abs(Number(hist[lo].ts || 0) - ts)) return lo - 1;
      return lo;
    };

    const temps = hist.flatMap((p) => {
      const arr = [];
      if (p.indoor_temp_s1 !== null && p.indoor_temp_s1 !== undefined) arr.push(Number(p.indoor_temp_s1));
      if (p.outdoor_temp !== null && p.outdoor_temp !== undefined) arr.push(Number(p.outdoor_temp));
      return arr;
    });
    temps.push(target);
    const minT = Math.floor(Math.min(...temps) - 2);
    const maxT = Math.ceil(Math.max(...temps) + 2);
    const offs = hist
      .filter((p) => p.offset_s1 !== null && p.offset_s1 !== undefined && Number.isFinite(Number(p.offset_s1)))
      .map((p) => Number(p.offset_s1));
    const minOff = (offs.length ? Math.min(-4, ...offs) : -4) - 0.5;
    const maxOff = (offs.length ? Math.max(4, ...offs) : 4) + 0.5;

    const muted = state.theme === "light" ? "#6e6e73" : "#8e96a8";
    const gridCol = state.theme === "light" ? "rgba(0,0,0,0.06)" : "rgba(255,255,255,0.07)";

    ctx.strokeStyle = gridCol;
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (ch * i) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();
      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      const tv = maxT - ((maxT - minT) * i) / 4;
      ctx.fillText(`${tv.toFixed(0)}°`, 8, y + 4);
      const ov = maxOff - ((maxOff - minOff) * i) / 4;
      ctx.fillText(`${ov >= 0 ? "+" : ""}${ov.toFixed(1)}K`, w - pad.r + 4, y + 4);
    }

    const drawLine = (fn, color, width = 2, dashed = false) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.setLineDash(dashed ? [5, 4] : []);
      ctx.beginPath();
      let started = false;
      hist.forEach((p) => {
        const yVal = fn(p);
        if (yVal === null || yVal === undefined || !Number.isFinite(yVal)) {
          started = false;
          return;
        }
        const x = xForTs(p.ts);
        if (!started) { ctx.moveTo(x, yVal); started = true; } else ctx.lineTo(x, yVal);
      });
      ctx.stroke();
      ctx.setLineDash([]);
    };

    const yT = (v) => pad.t + ((maxT - v) / Math.max(1e-6, maxT - minT)) * ch;
    const yO = (v) => pad.t + ((maxOff - v) / Math.max(1e-6, maxOff - minOff)) * ch;

    drawLine((p) => (p.outdoor_temp !== null && p.outdoor_temp !== undefined ? yT(Number(p.outdoor_temp)) : null), "#64d2ff", 1.7, true);
    drawLine((p) => (p.offset_s1 !== null && p.offset_s1 !== undefined && Number.isFinite(Number(p.offset_s1)) ? yO(Number(p.offset_s1)) : null), "#bf5af2", 2.0, false);
    drawLine(() => yT(target), "#ff9f0a", 1.8, true);
    drawLine((p) => (p.indoor_temp_s1 !== null && p.indoor_temp_s1 !== undefined ? yT(Number(p.indoor_temp_s1)) : null), "#30d158", 2.6, false);

    const indoorLabels = xLabelCount(cw, 5, 58);
    for (let i = 0; i <= indoorLabels; i++) {
      const ts = t0 + ((t1 - t0) * i) / indoorLabels;
      const x = xForTs(ts);
      const lbl = fmtTime(ts);
      ctx.fillStyle = muted;
      ctx.fillText(lbl, x - 14, h - 8);
    }

    const tip = document.getElementById("indoorChartTooltip");
    canvas.onmousemove = (ev) => {
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      if (mx < pad.l || mx > w - pad.r) { tip.style.display = "none"; return; }
      const tsAt = t0 + ((mx - pad.l) / cw) * tSpan;
      const idx = nearestIdxByTs(tsAt);
      const p = hist[idx];
      const tm = fmtTime(p.ts);
      const offStr = p.offset_s1 !== null && p.offset_s1 !== undefined && Number.isFinite(Number(p.offset_s1))
        ? `${Number(p.offset_s1) >= 0 ? "+" : ""}${fmt(p.offset_s1, 1)} K`
        : "—";
      tip.innerHTML =
        `<strong>${escapeHtml(tm)}</strong><br/>` +
        `🟢 Inne: ${fmt(p.indoor_temp_s1, 1)} °C (Mål ${fmt(target, 1)} °C)<br/>` +
        `🟣 Kurva: ${escapeHtml(offStr)} • ❄️ Ute: ${fmt(p.outdoor_temp, 1)} °C`;
      tip.style.display = "block";
      tip.style.left = `${Math.min(w - 220, mx + 12)}px`;
      tip.style.top = "18px";
    };
    canvas.onmouseleave = () => { tip.style.display = "none"; };
  };

  NP.drawWeatherChart = function drawWeatherChart() {
    const { state, fmt, escapeHtml } = NP;
    const canvas = document.getElementById("weatherChartCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const sched = (state.evaluation && state.evaluation.schedule) || [];
    const { ctx, w, h } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, w, h);
    if (!sched.length) return;

    const pad = { l: 44, r: 44, t: 24, b: 30 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    // P3-13: missing forecast/offset stays null and breaks the line —
    // never plotted as 0 °C / 0 K.
    const numOrNull = (v) => (v === null || v === undefined || !Number.isFinite(Number(v)) ? null : Number(v));
    const temps = sched.map((s) => numOrNull(s.outdoor_forecast)).filter((v) => v !== null);
    const winds = sched.map((s) => Number(s.wind_ms || 0));
    const offs = sched.map((s) => numOrNull(s.weather_offset)).filter((v) => v !== null);
    const minT = Math.min(-10, ...temps) - 2;
    const maxT = Math.max(15, ...temps, ...winds) + 2;
    const minO = Math.min(-3.5, ...offs) - 0.5;
    const maxO = Math.max(3.5, ...offs) + 0.5;

    const muted = state.theme === "light" ? "#6e6e73" : "#8e96a8";
    const gridCol = state.theme === "light" ? "rgba(0,0,0,0.06)" : "rgba(255,255,255,0.07)";

    ctx.strokeStyle = gridCol;
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (ch * i) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();
      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      const tv = maxT - ((maxT - minT) * i) / 4;
      ctx.fillText(`${tv.toFixed(0)}°`, 8, y + 4);
      const ov = maxO - ((maxO - minO) * i) / 4;
      ctx.fillText(`${ov >= 0 ? "+" : ""}${ov.toFixed(1)}K`, w - pad.r + 4, y + 4);
    }

    const barW = Math.max(2, cw / sched.length - 1.5);
    sched.forEach((s, idx) => {
      const x = pad.l + (idx / sched.length) * cw;
      const windH = (Math.max(0, Number(s.wind_ms || 0)) / Math.max(18, maxT)) * (ch * 0.55);
      ctx.fillStyle = "rgba(10, 132, 255, 0.25)";
      ctx.fillRect(x, pad.t + ch - windH, barW, windH);
      if (idx % Math.max(1, Math.ceil(sched.length / xLabelCount(cw, 7, 58))) === 0) {
        const lbl = fmtTime(s.ts);
        ctx.fillStyle = muted;
        ctx.fillText(lbl, x, h - 8);
      }
    });

    const yT = (v) => pad.t + ((maxT - v) / Math.max(1e-6, maxT - minT)) * ch;
    const yO = (v) => pad.t + ((maxO - v) / Math.max(1e-6, maxO - minO)) * ch;

    ctx.strokeStyle = "#ff9f0a";
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    let offStarted = false;
    sched.forEach((s, idx) => {
      const ov = numOrNull(s.weather_offset);
      if (ov === null) {
        offStarted = false;
        return;
      }
      const x = pad.l + (idx / sched.length) * cw;
      const xNext = pad.l + ((idx + 1) / sched.length) * cw;
      const y = yO(ov);
      if (!offStarted) {
        ctx.moveTo(x, y);
        offStarted = true;
      } else ctx.lineTo(x, y);
      ctx.lineTo(xNext, y);
    });
    ctx.stroke();

    ctx.strokeStyle = "#64d2ff";
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    let tempStarted = false;
    sched.forEach((s, idx) => {
      const tv = numOrNull(s.outdoor_forecast);
      if (tv === null) {
        tempStarted = false;
        return;
      }
      const x = pad.l + ((idx + 0.5) / sched.length) * cw;
      const y = yT(tv);
      if (!tempStarted) {
        ctx.moveTo(x, y);
        tempStarted = true;
      } else ctx.lineTo(x, y);
    });
    ctx.stroke();

    drawScheduleNowLine(ctx, sched, pad, cw, ch, state.theme, state.lang);

    const tip = document.getElementById("weatherChartTooltip");
    canvas.onmousemove = (ev) => {
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      if (mx < pad.l || mx > w - pad.r) { tip.style.display = "none"; return; }
      const idx = Math.min(sched.length - 1, Math.max(0, Math.floor(((mx - pad.l) / cw) * sched.length)));
      const it = sched[idx];
      const tm = fmtTime(it.ts);
      const wOff = numOrNull(it.weather_offset);
      tip.innerHTML =
        `<strong>${escapeHtml(tm)}</strong><br/>` +
        `❄️ Ute: ${fmt(it.outdoor_forecast, 1)} °C • 💨 Vind: ${fmt(it.wind_ms, 1)} m/s<br/>` +
        `☀️ Sol: ${fmt(it.solar_wm2, 0)} W/m² • 🟠 Väder: ${wOff === null ? "—" : `${wOff >= 0 ? "+" : ""}${fmt(wOff, 1)} K`}`;
      tip.style.display = "block";
      tip.style.left = `${Math.min(w - 225, mx + 12)}px`;
      tip.style.top = "18px";
    };
    canvas.onmouseleave = () => { tip.style.display = "none"; };
  };

  // ==================================================================
  // 6. Long-Term Daily History & Borehole Trend Chart (Multi-Year SQLite)
  // ==================================================================
  NP.drawDailyHistoryChart = function drawDailyHistoryChart() {
    const { state, fmt, escapeHtml } = NP;
    const canvas = document.getElementById("dailyHistoryCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const { ctx, w, h } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, w, h);

    const days = (state.dailyHistory && state.dailyHistory.days) || [];
    const muted = state.theme === "light" ? "#6e6e73" : "#8e96a8";
    const gridCol = state.theme === "light" ? "rgba(0,0,0,0.06)" : "rgba(255,255,255,0.07)";

    if (!days.length) {
      ctx.fillStyle = muted;
      ctx.font = "13px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(
        state.lang === "en" ? "Collecting daily history..." : "Samlar in dygnsdata...",
        w / 2,
        h / 2
      );
      ctx.textAlign = "left";
      return;
    }

    const prof = (state.config && state.config.pump_profile) || {};
    const ptype = prof.pump_type || "ground";
    const boreholes = Number(prof.boreholes || 1);
    const hasHole2 =
      ptype === "ground" &&
      boreholes >= 2 &&
      days.some((d) => d.brine_in_2_avg !== null && d.brine_in_2_avg !== undefined);

    const pad = { l: 48, r: 44, t: 18, b: 28 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    const tempVals = [];
    days.forEach((d) => {
      if (d.outdoor_avg !== null && d.outdoor_avg !== undefined) tempVals.push(Number(d.outdoor_avg));
      if (ptype === "ground") {
        if (d.brine_in_avg !== null && d.brine_in_avg !== undefined) tempVals.push(Number(d.brine_in_avg));
        if (d.brine_out_avg !== null && d.brine_out_avg !== undefined) tempVals.push(Number(d.brine_out_avg));
        if (hasHole2 && d.brine_in_2_avg !== null && d.brine_in_2_avg !== undefined) {
          tempVals.push(Number(d.brine_in_2_avg));
        }
      } else if (d.supply_avg !== null && d.supply_avg !== undefined) {
        tempVals.push(Number(d.supply_avg));
      }
    });
    const minT = tempVals.length ? Math.min(-5, ...tempVals) - 2 : -10;
    const maxT = tempVals.length ? Math.max(10, ...tempVals) + 2 : 15;
    const maxH = 24;

    ctx.strokeStyle = gridCol;
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (ch * i) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();

      const tVal = maxT - ((maxT - minT) * i) / 4;
      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      ctx.fillText(`${tVal.toFixed(0)}°C`, 6, y + 4);

      const hVal = maxH * (1 - i / 4);
      ctx.fillText(`${hVal.toFixed(0)}h`, w - pad.r + 6, y + 4);
    }

    // P3-14: time-based x-axis from the day dates (not index-based).
    const dayMs = days.map((d) => Date.parse(`${d.day}T12:00:00`));
    const d0 = Math.min(...dayMs);
    const d1 = Math.max(...dayMs);
    const dSpan = Math.max(86400000, d1 - d0);
    const xForDay = (ms) => pad.l + ((ms - d0) / dSpan) * cw;
    const barW = Math.max(2, (86400000 / dSpan) * cw - 2);
    days.forEach((d, idx) => {
      const x = xForDay(dayMs[idx]) - barW / 2;
      const runH = Math.min(24, Number(d.heating_hours || 0) + Number(d.hotwater_hours || 0));
      const auxH = Math.min(runH > 0 ? runH : 24, Number(d.heater_hours || 0));
      const barH = (runH / maxH) * ch;
      ctx.fillStyle = "rgba(48, 209, 88, 0.25)";
      ctx.fillRect(x, pad.t + ch - barH, barW, barH);
      if (auxH > 0.05) {
        const auxPx = (auxH / maxH) * ch;
        ctx.fillStyle = "rgba(255, 69, 58, 0.65)";
        ctx.fillRect(x, pad.t + ch - auxPx, barW, auxPx);
      }

      const labelEvery = Math.max(1, Math.ceil(days.length / 7));
      if (idx % labelEvery === 0 || idx === days.length - 1) {
        ctx.fillStyle = muted;
        ctx.font = "10.5px sans-serif";
        ctx.fillText(String(d.day || "").slice(5), x, h - 8);
      }
    });

    const xAt = (idx) => xForDay(dayMs[idx]);
    const yT = (v) => pad.t + ((maxT - v) / Math.max(1e-6, maxT - minT)) * ch;

    const drawLine = (key, color, width = 2.2, dashed = false) => {
      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.setLineDash(dashed ? [5, 4] : []);
      ctx.beginPath();
      let started = false;
      days.forEach((d, idx) => {
        const v = d[key];
        if (v === null || v === undefined) {
          started = false;
          return;
        }
        const x = xAt(idx);
        const y = yT(Number(v));
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
      });
      ctx.stroke();
      ctx.restore();
    };

    drawLine("outdoor_avg", "#bf5af2", 1.8, true);
    if (ptype === "ground") {
      drawLine("brine_in_avg", "#38bdf8", 2.4, false);
      drawLine("brine_out_avg", "#60a5fa", 2.0, false);
      if (hasHole2) {
        drawLine("brine_in_2_avg", "#2dd4bf", 2.0, true);
      }
    } else {
      drawLine("supply_avg", "#ff9f0a", 2.4, false);
    }

    const tip = document.getElementById("dailyHistoryTooltip");
    if (!tip) return;
    canvas.onmousemove = (ev) => {
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      if (mx < pad.l || mx > w - pad.r) {
        tip.style.display = "none";
        return;
      }
      const msAt = d0 + ((mx - pad.l) / cw) * dSpan;
      let idx = 0;
      let bestDiff = Infinity;
      dayMs.forEach((ms, i) => {
        const diff = Math.abs(ms - msAt);
        if (diff < bestDiff) {
          bestDiff = diff;
          idx = i;
        }
      });
      const d = days[idx];
      const isEn = state.lang === "en";
      let html = `<strong>${escapeHtml(d.day)}</strong><br/>`;
      html += `${isEn ? "Outdoor" : "Ute"}: ${fmt(d.outdoor_avg, 1)} °C (min ${fmt(d.outdoor_min, 1)} °C)<br/>`;
      if (ptype === "ground") {
        html += `KB 1: ${fmt(d.brine_in_avg, 1)} / ${fmt(d.brine_out_avg, 1)} °C (min ${fmt(d.brine_in_min, 1)} / ${fmt(d.brine_out_min, 1)})<br/>`;
        if (hasHole2 && d.brine_in_2_avg !== null && d.brine_in_2_avg !== undefined) {
          html += `KB 2: ${fmt(d.brine_in_2_avg, 1)} / ${fmt(d.brine_out_2_avg, 1)} °C<br/>`;
        }
        html += `ΔT: KB ${fmt(d.kb_dt_avg, 1)} K • VB ${fmt(d.vb_dt_avg, 1)} K<br/>`;
      } else {
        html += `${isEn ? "Supply avg" : "Framledn."}: ${fmt(d.supply_avg, 1)} °C • VB ΔT ${fmt(d.vb_dt_avg, 1)} K<br/>`;
      }
      html += `${isEn ? "Heat" : "Värme"} ${fmt(d.heating_hours, 1)}h · VV ${fmt(d.hotwater_hours, 1)}h`;
      if (Number(d.heater_hours || 0) > 0.05) {
        html += ` · ⚡ ${fmt(d.heater_hours, 1)}h`;
      }
      // E3: measured aux-heater energy for the day (null = not measured).
      // Daily values are measured only — no "(uppskattat)" marker (P3-2).
      if (d.heater_kwh !== null && d.heater_kwh !== undefined) {
        html += `<br/>⚡ ${isEn ? "Aux heater" : "Elpatron"}: ${fmt(d.heater_kwh, 1)} kWh`;
      }
      html += ` · ${Number(d.compressor_starts || 0)} ${isEn ? "starts" : "starter"}`;
      if (d.price_avg !== null && d.price_avg !== undefined) {
        html += `<br/>${isEn ? "Price avg / run" : "Elpris snitt / drift"}: ${fmt(d.price_avg, 2)} / ${fmt(d.price_run_avg, 2)} kr`;
      }
      tip.innerHTML = html;
      tip.style.display = "block";
      tip.style.left = `${Math.min(w - 255, Math.max(8, mx + 12))}px`;
      tip.style.top = "14px";
    };
    canvas.onmouseleave = () => {
      tip.style.display = "none";
    };
  };
})();
