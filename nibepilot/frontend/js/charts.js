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

  function clearChartPointer(canvas, tooltipId) {
    canvas.onpointermove = null;
    canvas.onpointerdown = null;
    canvas.onpointerleave = null;
    canvas.onmousemove = null;
    canvas.onmouseleave = null;
    const host = canvas.parentElement;
    if (host) {
      const cross = host.querySelector(".chart-crosshair");
      if (cross) cross.style.display = "none";
    }
    if (tooltipId) {
      const tip = document.getElementById(tooltipId);
      if (tip) tip.style.display = "none";
    }
  }

  // ==================================================================
  // v1.9.25: shared chart look. One time axis, stacked panels (one
  // unit per panel, never two y-axes), fixed colours per quantity and
  // labels at the end of each line instead of a long legend.
  // ==================================================================
  NP.chartColors = function chartColors() {
    const light = !(NP.state && NP.state.theme !== "light");
    return light
      ? {
          supply: "#e76624",
          ret: "#257de0",
          target: "#8a8a8e",
          offset: "#6a4ce2",
          outdoor: "#00a888",
          heater: "#ec4647",
          dm: "#6a4ce2",
          wind: "rgba(110, 120, 140, 0.45)",
          cheap: "rgba(46, 158, 79, 0.60)",
          normal: "rgba(142, 150, 168, 0.45)",
          expensive: "rgba(236, 70, 71, 0.62)",
          cheapBand: "rgba(0, 138, 23, 0.08)",
          expensiveBand: "rgba(236, 70, 71, 0.08)",
          runBar: "rgba(37, 125, 224, 0.35)",
          text: "#3a3a3c",
          muted: "#6e6e73",
          grid: "rgba(0, 0, 0, 0.07)",
          zero: "rgba(0, 0, 0, 0.22)",
          cross: "rgba(0, 0, 0, 0.35)",
          past: "rgba(0, 0, 0, 0.035)",
          stopZone: "rgba(0, 0, 0, 0.07)",
          now: "#257de0",
        }
      : {
          supply: "#f47230",
          ret: "#338ced",
          target: "#9a9aa0",
          offset: "#8f76f0",
          outdoor: "#00b894",
          heater: "#ff5a5b",
          dm: "#8f76f0",
          wind: "rgba(160, 170, 190, 0.40)",
          cheap: "rgba(60, 190, 100, 0.55)",
          normal: "rgba(142, 150, 168, 0.40)",
          expensive: "rgba(255, 90, 91, 0.58)",
          cheapBand: "rgba(60, 190, 100, 0.10)",
          expensiveBand: "rgba(255, 90, 91, 0.10)",
          runBar: "rgba(51, 140, 237, 0.55)",
          text: "#e5e7ee",
          muted: "#8e96a8",
          grid: "rgba(255, 255, 255, 0.07)",
          zero: "rgba(255, 255, 255, 0.25)",
          cross: "rgba(255, 255, 255, 0.45)",
          past: "rgba(0, 0, 0, 0.14)",
          stopZone: "rgba(255, 255, 255, 0.07)",
          now: "rgba(255, 255, 255, 0.88)",
        };
  };

  const finiteOrNull = (v) => (v === null || v === undefined || v === "" || !Number.isFinite(Number(v)) ? null : Number(v));
  NP.chartNum = finiteOrNull;

  // Nice round tick values for [min, max] with about `count` steps.
  function niceTicks(min, max, count) {
    const span = Math.max(1e-6, max - min);
    const raw = span / Math.max(1, count);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10) * mag;
    const out = [];
    for (let v = Math.ceil(min / step - 1e-9) * step; v <= max + 1e-9; v += step) out.push(Math.round(v * 1000) / 1000);
    return { ticks: out, step };
  }

  function fmtTick(v, step, unit, signed) {
    const dec = step < 1 ? (step < 0.5 ? 2 : 1) : 0;
    const s = `${signed && v > 0 ? "+" : ""}${v.toFixed(dec)}`;
    return unit ? `${s}${unit}` : s;
  }

  // Scale of one panel from its series (bars start at 0).
  function panelScale(panel) {
    if (panel.fixed) return { min: panel.fixed.min, max: panel.fixed.max };
    let lo = Infinity;
    let hi = -Infinity;
    panel.series.forEach((s) => {
      (s.points || []).forEach((pt) => {
        const v = pt[1];
        if (v === null) return;
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      });
      if (s.type === "bars") {
        lo = Math.min(lo, 0);
        hi = Math.max(hi, 0);
      }
    });
    (panel.hLines || []).forEach((hl) => {
      lo = Math.min(lo, hl.v);
      hi = Math.max(hi, hl.v);
    });
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) {
      lo = panel.emptyMin !== undefined ? panel.emptyMin : 0;
      hi = panel.emptyMax !== undefined ? panel.emptyMax : 1;
    }
    if (panel.includeZero) {
      lo = Math.min(lo, 0);
      hi = Math.max(hi, 0);
    }
    const minSpan = panel.minSpan || 1;
    if (hi - lo < minSpan) {
      const mid = (hi + lo) / 2;
      lo = mid - minSpan / 2;
      hi = mid + minSpan / 2;
    }
    const padV = (hi - lo) * 0.08;
    const barsOnly = panel.series.every((s) => s.type === "bars");
    return { min: barsOnly && lo >= 0 ? 0 : lo - padV, max: hi + (barsOnly ? padV * 2 : padV) };
  }

  function xTickLabel(ts, mode, lang) {
    const loc = lang === "en" ? "en-GB" : "sv-SE";
    const d = new Date(ts * 1000);
    if (mode === "date") return d.toLocaleDateString(loc, { day: "numeric", month: "short" });
    if (mode === "weekdayOnly") return d.toLocaleDateString(loc, { weekday: "short" });
    if (mode === "weekday") return `${d.toLocaleDateString(loc, { weekday: "short" })} ${fmtTime(ts)}`;
    return fmtTime(ts);
  }

  /**
   * Draws stacked panels that share one time axis.
   * opts: {
   *   t0, t1 (seconds), xMode: "time"|"weekday"|"date", nowTs,
   *   bands: [{t0, t1, fill}]            background behind all panels,
   *   panels: [{weight, title, unit, signed, minSpan, includeZero, fixed,
   *             hLines: [{v, color, dash}],
   *             series: [{label, color, width, dash, type: "line"|"step"|"bars",
   *                       points: [[ts, v|null]], slot (s, bars/step width),
   *                       barColor(i) , endLabel (default true), valueFmt(v)}]}],
   *   marks: [{t0, t1, color}]           thin strip under the first panel,
   *   tooltipEl, tooltip(ts) -> html|null, emptyText
   * }
   */
  NP.drawPanels = function drawPanels(canvas, opts) {
    const { state } = NP;
    const col = NP.chartColors();
    const { ctx, w, h } = prepareCanvas(canvas);
    ctx.clearRect(0, 0, w, h);
    const narrow = w < 560;
    const t0 = Number(opts.t0);
    const t1 = Math.max(t0 + 1, Number(opts.t1));
    const panels = (opts.panels || []).filter(Boolean);
    const hasEndLabels = panels.some((p) => p.series.some((s) => s.endLabel !== false && s.type !== "bars"));
    const pad = { l: 44, r: hasEndLabels ? (narrow ? 54 : 104) : 14, t: 20, b: 24 };
    const titleH = 16;
    const gap = 8;
    const marksH = opts.marks && opts.marks.length ? 8 : 0;
    const cw = w - pad.l - pad.r;
    const totalWeight = panels.reduce((a, p) => a + (p.weight || 1), 0) || 1;
    const usable = h - pad.t - pad.b - marksH - (panels.length - 1) * (gap + titleH);
    const xForTs = (ts) => pad.l + ((Number(ts) - t0) / (t1 - t0)) * cw;
    ctx.font = "11px sans-serif";
    ctx.textBaseline = "alphabetic";

    if (!panels.length || cw < 40) return null;

    // Panel geometry.
    let y = pad.t;
    const geo = panels.map((p, i) => {
      if (i > 0) y += gap + titleH;
      const ph = Math.max(36, (usable * (p.weight || 1)) / totalWeight);
      const g = { top: y, h: ph, scale: panelScale(p) };
      y += ph;
      if (i === 0) y += marksH;
      return g;
    });
    const plotTop = geo[0].top;
    const plotBottom = geo[geo.length - 1].top + geo[geo.length - 1].h;

    // Background bands (price) and past tint.
    (opts.bands || []).forEach((b) => {
      const x0 = Math.max(pad.l, xForTs(b.t0));
      const x1 = Math.min(pad.l + cw, xForTs(b.t1));
      if (x1 <= x0) return;
      ctx.fillStyle = b.fill;
      geo.forEach((g) => ctx.fillRect(x0, g.top, x1 - x0, g.h));
    });
    const nowTs = finiteOrNull(opts.nowTs);
    const xNow = nowTs !== null && nowTs > t0 && nowTs <= t1 ? xForTs(nowTs) : null;
    if (xNow !== null && opts.pastTint !== false) {
      ctx.fillStyle = col.past;
      geo.forEach((g) => ctx.fillRect(pad.l, g.top, xNow - pad.l, g.h));
    }

    const endLabels = [];
    panels.forEach((p, pi) => {
      const g = geo[pi];
      const { min, max } = g.scale;
      const yFor = (v) => g.top + ((max - v) / Math.max(1e-6, max - min)) * g.h;
      g.yFor = yFor;

      // Title above the panel, left aligned.
      ctx.fillStyle = col.muted;
      ctx.font = "600 11px sans-serif";
      ctx.textAlign = "left";
      if (p.title) ctx.fillText(p.title, pad.l, g.top - 5);

      // Grid + y ticks.
      ctx.font = "11px sans-serif";
      let want = Math.max(1, Math.min(4, Math.floor(g.h / 26)));
      let nt = niceTicks(min, max, want);
      while (nt.ticks.length < 2 && want < 8) nt = niceTicks(min, max, ++want);
      const { ticks, step } = nt;
      ticks.forEach((tv) => {
        const ty = yFor(tv);
        ctx.strokeStyle = tv === 0 && min < 0 ? col.zero : col.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(pad.l, Math.round(ty) + 0.5);
        ctx.lineTo(pad.l + cw, Math.round(ty) + 0.5);
        ctx.stroke();
        ctx.fillStyle = col.muted;
        ctx.textAlign = "right";
        ctx.fillText(fmtTick(tv, step, p.unit || "", p.signed), pad.l - 6, ty + 4);
      });
      ctx.textAlign = "left";

      (p.hLines || []).forEach((hl) => {
        ctx.save();
        ctx.strokeStyle = hl.color || col.target;
        ctx.lineWidth = 1.5;
        ctx.setLineDash(hl.dash || [5, 4]);
        ctx.beginPath();
        ctx.moveTo(pad.l, yFor(hl.v));
        ctx.lineTo(pad.l + cw, yFor(hl.v));
        ctx.stroke();
        ctx.restore();
      });

      ctx.save();
      ctx.beginPath();
      ctx.rect(pad.l, g.top - 2, cw, g.h + 4);
      ctx.clip();
      p.series.forEach((s) => {
        const pts = s.points || [];
        if (s.type === "bars") {
          const slot = s.slot || 3600;
          const bw = Math.max(1, (slot / (t1 - t0)) * cw - (cw / ((t1 - t0) / slot) > 6 ? 2 : 0.5));
          const base = yFor(Math.max(min, 0));
          pts.forEach((pt, i) => {
            const x = xForTs(pt[0]);
            if (pt[1] === null) {
              if (s.missingColor) {
                ctx.fillStyle = s.missingColor;
                ctx.fillRect(x, base - 2, bw, 2);
              }
              return;
            }
            const yv = yFor(pt[1]);
            ctx.fillStyle = s.barColor ? s.barColor(i) : s.color;
            const top = Math.min(yv, base);
            const bh = Math.max(1, Math.abs(base - yv));
            if (bh > 4 && bw > 4) {
              const r = 2;
              ctx.beginPath();
              ctx.moveTo(x, top + bh);
              ctx.lineTo(x, top + r);
              ctx.arcTo(x, top, x + r, top, r);
              ctx.lineTo(x + bw - r, top);
              ctx.arcTo(x + bw, top, x + bw, top + r, r);
              ctx.lineTo(x + bw, top + bh);
              ctx.closePath();
              ctx.fill();
            } else {
              ctx.fillRect(x, top, bw, bh);
            }
          });
          return;
        }
        ctx.strokeStyle = s.color;
        ctx.lineWidth = s.width || 2;
        ctx.lineJoin = "round";
        ctx.setLineDash(s.dash || []);
        ctx.beginPath();
        let started = false;
        let last = null;
        pts.forEach((pt, i) => {
          if (pt[1] === null) {
            started = false;
            return;
          }
          const x = xForTs(pt[0]);
          const yv = yFor(pt[1]);
          if (!started) {
            ctx.moveTo(x, yv);
            started = true;
          } else if (s.type === "step") {
            ctx.lineTo(x, yFor(last[1]));
            ctx.lineTo(x, yv);
          } else {
            ctx.lineTo(x, yv);
          }
          if (s.type === "step") {
            const next = pts[i + 1];
            if (!next || next[1] === null) ctx.lineTo(xForTs(next ? next[0] : pt[0] + (s.slot || 0)), yv);
          }
          last = pt;
        });
        ctx.stroke();
        ctx.setLineDash([]);
        if (s.endLabel !== false) {
          let lastPt = null;
          for (let i = pts.length - 1; i >= 0; i--) {
            if (pts[i][1] !== null) {
              lastPt = pts[i];
              break;
            }
          }
          if (lastPt) {
            const vf = s.valueFmt || ((v) => `${v.toFixed(1)}${p.unit || ""}`);
            endLabels.push({
              panel: pi,
              y: yFor(lastPt[1]),
              color: s.color,
              dash: s.dash,
              text: narrow ? vf(lastPt[1]) : `${s.short || s.label} ${vf(lastPt[1])}`,
            });
          }
        }
      });
      ctx.restore();
    });

    // End-of-line labels: coloured dash + text in text ink, pushed apart.
    ctx.font = "11px sans-serif";
    panels.forEach((p, pi) => {
      const g = geo[pi];
      const items = endLabels.filter((e) => e.panel === pi).sort((a, b) => a.y - b.y);
      const minGap = 13;
      for (let i = 1; i < items.length; i++) {
        if (items[i].y - items[i - 1].y < minGap) items[i].y = items[i - 1].y + minGap;
      }
      const bottom = g.top + g.h + 4;
      for (let i = items.length - 1; i >= 0; i--) {
        const lim = i === items.length - 1 ? bottom : items[i + 1].y - minGap;
        if (items[i].y > lim) items[i].y = lim;
      }
      items.forEach((e) => {
        const x = pad.l + cw + 6;
        ctx.save();
        ctx.strokeStyle = e.color;
        ctx.lineWidth = 2.5;
        ctx.setLineDash(e.dash ? [3, 2] : []);
        ctx.beginPath();
        ctx.moveTo(x, e.y);
        ctx.lineTo(x + 8, e.y);
        ctx.stroke();
        ctx.restore();
        ctx.fillStyle = col.text;
        ctx.textAlign = "left";
        let txt = e.text;
        const maxW = pad.r - 18;
        while (txt.length > 3 && ctx.measureText(txt).width > maxW) txt = txt.slice(0, -1);
        ctx.fillText(txt, x + 11, e.y + 4);
      });
    });

    // Marks strip (aux heater) under the first panel.
    if (marksH) {
      const my = geo[0].top + geo[0].h + 2;
      ctx.fillStyle = col.grid;
      ctx.fillRect(pad.l, my, cw, marksH - 3);
      opts.marks.forEach((m) => {
        const x0 = Math.max(pad.l, xForTs(m.t0));
        const x1 = Math.min(pad.l + cw, Math.max(x0 + 1.5, xForTs(m.t1)));
        ctx.fillStyle = m.color || col.heater;
        ctx.fillRect(x0, my, x1 - x0, marksH - 3);
      });
    }

    // Now line.
    if (xNow !== null) {
      ctx.save();
      ctx.strokeStyle = col.now;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(xNow, plotTop);
      ctx.lineTo(xNow, plotBottom);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = col.now;
      ctx.font = "600 10.5px sans-serif";
      const lbl = `${state.lang === "en" ? "Now" : "Nu"} ${fmtTime(nowTs)}`;
      const lw = ctx.measureText(lbl).width;
      ctx.font = "600 11px sans-serif";
      const titleW = panels[0].title ? ctx.measureText(panels[0].title).width : 0;
      ctx.font = "600 10.5px sans-serif";
      const lx = Math.max(pad.l, Math.min(pad.l + cw - lw, xNow - lw / 2));
      if (lx < pad.l + titleW + 10) {
        // Would collide with the panel title: put it inside, right of the line.
        ctx.fillText(lbl, Math.min(pad.l + cw - lw - 2, xNow + 5), plotTop + 12);
      } else {
        ctx.fillText(lbl, lx, plotTop - 6);
      }
      ctx.font = "11px sans-serif";
    }

    // Shared x axis at the bottom.
    const mode = opts.xMode || "time";
    const lblW = mode === "weekday" ? 84 : mode === "date" ? 56 : 46;
    const n = xLabelCount(cw, 6, lblW + 14);
    ctx.fillStyle = col.muted;
    ctx.font = "11px sans-serif";
    if (mode === "weekdayOnly") {
      // One label per day, centred, with a faint day separator.
      for (let ts = t0; ts < t1; ts += 86400) {
        const x = xForTs(ts);
        if (ts > t0) {
          ctx.fillStyle = col.grid;
          geo.forEach((g) => ctx.fillRect(Math.round(x), g.top, 1, g.h));
        }
        ctx.fillStyle = col.muted;
        ctx.textAlign = "center";
        ctx.fillText(xTickLabel(ts, mode, state.lang), xForTs(ts + 43200), h - 7);
      }
    }
    for (let i = 0; mode !== "weekdayOnly" && i <= n; i++) {
      const ts = t0 + ((t1 - t0) * i) / n;
      const x = xForTs(ts);
      ctx.textAlign = i === 0 ? "left" : i === n ? "right" : "center";
      ctx.fillText(xTickLabel(ts, mode, state.lang), x, h - 7);
    }
    ctx.textAlign = "left";

    // Hover: crosshair across all panels + one tooltip.
    const tip = opts.tooltipEl;
    const host = canvas.parentElement;
    let cross = host.querySelector(".chart-crosshair");
    if (!cross) {
      cross = document.createElement("div");
      cross.className = "chart-crosshair";
      host.appendChild(cross);
    }
    cross.style.top = `${plotTop}px`;
    cross.style.height = `${plotBottom - plotTop}px`;
    cross.style.background = col.cross;
    cross.style.display = "none";
    const hide = () => {
      cross.style.display = "none";
      if (tip) tip.style.display = "none";
    };
    canvas.onpointermove = (ev) => {
      const r = canvas.getBoundingClientRect();
      const mx = ev.clientX - r.left;
      if (mx < pad.l || mx > pad.l + cw) {
        hide();
        return;
      }
      const ts = t0 + ((mx - pad.l) / cw) * (t1 - t0);
      const html = opts.tooltip ? opts.tooltip(ts) : null;
      cross.style.left = `${Math.round(mx)}px`;
      cross.style.display = "block";
      if (!tip || !html) {
        if (tip) tip.style.display = "none";
        return;
      }
      tip.innerHTML = html;
      tip.style.display = "block";
      const tw = tip.offsetWidth || 200;
      const left = mx + 14 + tw > w ? Math.max(4, mx - 14 - tw) : mx + 14;
      tip.style.left = `${left}px`;
      tip.style.top = `${Math.max(4, plotTop)}px`;
    };
    canvas.onpointerdown = canvas.onpointermove;
    canvas.onpointerleave = hide;
    canvas.onmousemove = null;
    canvas.onmouseleave = null;
    return { pad, geo, xForTs, cw };
  };

  // Index of the row closest in time (rows sorted by ts).
  NP.nearestByTs = function nearestByTs(rows, ts, key = "ts") {
    if (!rows.length) return -1;
    let lo = 0;
    let hi = rows.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (Number(rows[mid][key]) < ts) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0 && Math.abs(Number(rows[lo - 1][key]) - ts) < Math.abs(Number(rows[lo][key]) - ts)) return lo - 1;
    return lo;
  };

  // Slot (start ts) containing ts, for hourly / 15-min schedules.
  NP.slotAt = function slotAt(rows, ts) {
    let idx = -1;
    for (let i = 0; i < rows.length; i++) {
      if (Number(rows[i].ts) <= ts) idx = i;
      else break;
    }
    return idx;
  };

  // Median spacing between rows, used as bar/step slot width.
  NP.slotSeconds = function slotSeconds(rows) {
    const d = [];
    for (let i = 1; i < rows.length && d.length < 50; i++) d.push(Number(rows[i].ts) - Number(rows[i - 1].ts));
    d.sort((a, b) => a - b);
    return d.length ? Math.max(60, d[Math.floor(d.length / 2)]) : 3600;
  };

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

    const col = NP.chartColors();
    const muted = col.muted;
    const gridCol = col.grid;
    const isEnC = state.lang === "en";
    NP.paintLegendKeys(canvas.closest(".grid-curve-control"));
    const actLeg = document.getElementById("curveLegendActive");
    if (actLeg) actLeg.style.display = Math.abs(activeOff - baseOff) >= 0.1 ? "" : "none";

    const stopX = Math.max(pad.l, Math.min(w - pad.r, xForOut(stopHeatC)));
    if (stopX > pad.l) {
      ctx.fillStyle = col.stopZone;
      ctx.fillRect(pad.l, pad.t, stopX - pad.l, ch);
      ctx.strokeStyle = col.target;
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

    // v1.9.25: the pump's min/max supply limits as grey dashed lines.
    [
      [minSup, isEnC ? "min" : "min"],
      [maxSup, isEnC ? "max" : "max"],
    ].forEach(([v, lbl]) => {
      if (!Number.isFinite(v) || v < minY || v > maxY) return;
      const y = yForSup(v);
      ctx.save();
      ctx.strokeStyle = col.target;
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 4]);
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      ctx.textAlign = "right";
      ctx.fillText(`${lbl} ${v.toFixed(0)}°`, w - pad.r - 4, lbl === "max" ? y - 5 : y + 13);
      ctx.textAlign = "left";
    });
    if (stopX > pad.l + 40) {
      ctx.fillStyle = muted;
      ctx.font = "11px sans-serif";
      ctx.fillText(isEnC ? "Heating stop" : "Värmestopp", pad.l + 4, pad.t + 13);
    }

    if (Math.abs(activeOff - baseOff) >= 0.1) {
      ctx.strokeStyle = col.offset;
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

    ctx.strokeStyle = col.supply;
    ctx.lineWidth = 2.6;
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
      ctx.globalAlpha = 0.25;
      ctx.fillStyle = col.supply;
      ctx.beginPath();
      ctx.arc(px, py, 10, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.fillStyle = col.supply;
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
      const head = `<strong>${isEn ? "Outdoor" : "Ute"} ${outC >= 0 ? "+" : ""}${outC.toFixed(1)} °C</strong>`;
      tip.innerHTML =
        head +
        (stopped
          ? NP.tipRow(col.target, isEn ? "Heating stop" : "Värmestopp", `≥ ${stopHeatC} °C`, true)
          : NP.tipRow(col.supply, isEn ? `Curve ${slope}, offset ${baseOff >= 0 ? "+" : ""}${baseOff}` : `Kurva ${slope}, förskjutning ${baseOff >= 0 ? "+" : ""}${baseOff}`, `${baseSup.toFixed(1)} °C`) +
            (Math.abs(activeOff - baseOff) >= 0.1
              ? NP.tipRow(col.offset, isEn ? "With NibePilot now" : "Med NibePilot nu", `${actSup.toFixed(1)} °C`, true)
              : ""));
      tip.style.display = "block";
      const tw = tip.offsetWidth || 220;
      tip.style.left = `${mx + 14 + tw > w ? Math.max(4, mx - 14 - tw) : mx + 14}px`;
      tip.style.top = "16px";
    };
    canvas.onmouseleave = () => {
      tip.style.display = "none";
    };
  };

  // VV-AI weekly view (Mon 00 – Sun 23): learned hot-water use on top,
  // planned charge temperature per hour below. Chosen cheap charge hours
  // are green in both panels.
  NP.drawVvAiChart = function drawVvAiChart() {
    const { state, fmt, hwModeName } = NP;
    const canvas = document.getElementById("vvAiCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const vvai = (state.evaluation && state.evaluation.vv_ai) || {};
    const wk = vvai.weekly_chart || [];
    const obsCur = Array.isArray(vvai.observed_168) ? vvai.observed_168 : null;
    const otherWk = Number(vvai.cycle_weeks || 1) === 2 && vvai.other_week && Array.isArray(vvai.other_week.profile_drop_c)
      ? vvai.other_week
      : null;
    const isEn = state.lang === "en";
    const col = NP.chartColors();
    const num = finiteOrNull;
    NP.paintLegendKeys(canvas.closest(".card"));
    canvas.parentElement.style.height = otherWk ? "430px" : "300px";
    if (!wk.length) {
      clearChartPointer(canvas, "vvAiTooltip");
      const { ctx, w, h } = prepareCanvas(canvas);
      ctx.clearRect(0, 0, w, h);
      return;
    }
    // A fixed Monday 00:00 local as time origin; only weekday + hour are shown.
    const monday = new Date(2026, 0, 5).getTime() / 1000;
    const tsOf = (i) => monday + i * 3600;
    const bands = [];
    wk.forEach((pt, i) => {
      if (pt.cheap_selected) bands.push({ t0: tsOf(i), t1: tsOf(i + 1), fill: col.cheapBand });
    });
    const curHow = Number(vvai.current_hour_of_week ?? -1);
    const activeParity = vvai.active_week_parity === "even" ? (isEn ? "even" : "jämn") : (isEn ? "odd" : "udda");
    const activeWkLbl = vvai.active_iso_week ? `${isEn ? "W" : "v. "}${vvai.active_iso_week}, ${activeParity}` : activeParity;

    // Shared Y-scale across both weeks when cycle_weeks === 2 so heights are directly comparable.
    let sharedFixed = null;
    if (otherWk) {
      let hi = 0;
      wk.forEach((pt) => {
        const v = num(pt.profile_drop_c);
        if (v !== null && v > hi) hi = v;
      });
      otherWk.profile_drop_c.forEach((rawV) => {
        const v = num(rawV);
        if (v !== null && v > hi) hi = v;
      });
      const maxSpan = Math.max(2, hi);
      sharedFixed = { min: 0, max: Math.ceil(maxSpan * 1.15 * 2) / 2 };
    }

    const obsPts = (arr, obsArr) =>
      arr.map((v, i) => [tsOf(i) + 1800, obsArr && obsArr[i] === false ? null : num(v)]);
    const unobsPts = (obsArr) =>
      obsArr ? obsArr.map((ok, i) => [tsOf(i), ok ? null : 0.25]) : [];

    const panels = [
      {
        weight: 1.35,
        title: otherWk
          ? (isEn ? `Learned hot-water use — this week (${activeWkLbl}) °C` : `Inlärd förbrukning — denna vecka (${activeWkLbl}) °C`)
          : (isEn ? "Learned hot-water use (BT6 drop) °C" : "Inlärd varmvattenförbrukning (BT6-fall) °C"),
        unit: "°",
        minSpan: 2,
        includeZero: true,
        fixed: sharedFixed || undefined,
        series: [
          ...(obsCur && obsCur.some((x) => !x)
            ? [{ label: isEn ? "Not learned" : "Inte inlärt", type: "bars", slot: 3600, barColor: () => (state.theme === "light" ? "rgba(100,116,139,0.22)" : "rgba(148,163,184,0.20)"), points: unobsPts(obsCur), endLabel: false }]
            : []),
          { label: isEn ? "Drop" : "Fall", color: col.ret, width: 2, points: obsPts(wk.map((pt) => pt.profile_drop_c), obsCur), endLabel: false },
        ],
      },
    ];

    if (otherWk) {
      const oPar = otherWk.parity === "even" ? (isEn ? "even" : "jämn") : (isEn ? "odd" : "udda");
      const oParCap = otherWk.parity === "even" ? (isEn ? "Even" : "Jämna") : (isEn ? "Odd" : "Udda");
      const oTitle = otherWk.is_prev_week
        ? (isEn ? `Learned hot-water use — last week (W${otherWk.iso_week}, ${oPar}) °C` : `Inlärd förbrukning — förra veckan (v. ${otherWk.iso_week}, ${oPar}) °C`)
        : (isEn ? `Learned hot-water use — ${oParCap} weeks (most recent W${otherWk.iso_week}) °C` : `Inlärd förbrukning — ${oParCap} veckor (senast v. ${otherWk.iso_week}) °C`);
      const oObs = Array.isArray(otherWk.observed) ? otherWk.observed : null;
      panels.push({
        weight: 1.35,
        title: oTitle,
        unit: "°",
        minSpan: 2,
        includeZero: true,
        fixed: sharedFixed,
        series: [
          ...(oObs && oObs.some((x) => !x)
            ? [{ label: isEn ? "Not learned" : "Inte inlärt", type: "bars", slot: 3600, barColor: () => (state.theme === "light" ? "rgba(100,116,139,0.22)" : "rgba(148,163,184,0.20)"), points: unobsPts(oObs), endLabel: false }]
            : []),
          { label: isEn ? "Drop" : "Fall", color: col.ret, width: 2, points: obsPts(otherWk.profile_drop_c, oObs), endLabel: false },
        ],
      });
    }

    panels.push({
      weight: 1,
      title: isEn ? "Planned charge temperature (this week) °C" : "Planerad laddtemperatur (denna vecka) °C",
      unit: "°",
      minSpan: 10,
      series: [
        {
          label: isEn ? "Plan" : "Plan",
          type: "bars",
          slot: 3600,
          barColor: (i) => (wk[i].cheap_selected ? col.cheap : col.normal),
          points: wk.map((pt, i) => [tsOf(i), Number(pt.plan_temp_c || 0) > 0 ? Number(pt.plan_temp_c) : null]),
        },
      ],
    });

    NP.drawPanels(canvas, {
      t0: monday,
      t1: tsOf(wk.length),
      xMode: "weekdayOnly",
      pastTint: false,
      nowTs: curHow >= 0 ? tsOf(curHow) + ((Date.now() / 1000) % 3600) : null,
      bands,
      panels,
      tooltipEl: document.getElementById("vvAiTooltip"),
      tooltip: (ts) => {
        const idx = Math.max(0, Math.min(wk.length - 1, Math.floor((ts - monday) / 3600)));
        const pt = wk[idx];
        if (!pt) return null;
        const d = new Date(tsOf(idx) * 1000);
        const head = `${d.toLocaleDateString(isEn ? "en-GB" : "sv-SE", { weekday: "short" })} ${String(idx % 24).padStart(2, "0")}:00`;
        const notLearnedTxt = isEn ? "Not learned yet" : "Inte inlärt än";
        let html = `<strong>${NP.escapeHtml(head)}</strong>`;
        if (obsCur && obsCur[idx] === false) {
          html += NP.tipRow(col.normal, isEn ? "This week" : "Denna vecka", notLearnedTxt);
        } else {
          const drop = num(pt.profile_drop_c);
          html += NP.tipRow(col.ret, otherWk ? (isEn ? "This week (BT6)" : "Denna vecka (BT6)") : (isEn ? "Learned use (BT6 drop)" : "Inlärd förbrukning (BT6-fall)"), drop === null ? "—" : `${drop.toFixed(1)} °C`);
        }
        if (otherWk) {
          const oObs = Array.isArray(otherWk.observed) ? otherWk.observed : null;
          if (oObs && oObs[idx] === false) {
            html += NP.tipRow(col.normal, otherWk.is_prev_week ? (isEn ? "Last week" : "Förra veckan") : (isEn ? "Other week" : "Andra veckan"), notLearnedTxt);
          } else {
            const oDrop = num(otherWk.profile_drop_c[idx]);
            html += NP.tipRow(col.ret, otherWk.is_prev_week ? (isEn ? "Last week (BT6)" : "Förra veckan (BT6)") : (isEn ? "Other week (BT6)" : "Andra veckan (BT6)"), oDrop === null ? "—" : `${oDrop.toFixed(1)} °C`);
          }
        }
        html += NP.tipRow(pt.cheap_selected ? col.cheap : col.normal, isEn ? "Hot water mode" : "Varmvattenläge", `${hwModeName(pt.mode)}${pt.plan_temp_c > 0 ? ` (${fmt(pt.plan_temp_c, 0)} °C)` : ""}`);
        if (pt.cheap_selected) html += NP.tipRow(col.cheap, isEn ? "Charge hour" : "Laddtimme", isEn ? "cheapest chosen" : "vald billigast");
        const pr = num(pt.price);
        if (pr !== null) {
          const rel = num(pt.rel_price);
          html += NP.tipRow(col.normal, isEn ? "Price" : "Elpris", `${pr.toFixed(2)} kr/kWh${rel !== null ? ` (${Math.round(rel * 100)} %)` : ""}`);
        }
        return html;
      },
    });
  };

  // Tooltip row: coloured key + label in text ink + value.
  NP.tipRow = function tipRow(color, label, value, dashed) {
    const esc = NP.escapeHtml;
    return (
      `<div class="tip-row"><i class="tip-key${dashed ? " tip-key-dash" : ""}" style="--k:${color}"></i>` +
      `<span>${esc(label)}</span><b>${esc(value)}</b></div>`
    );
  };

  // Paints legend keys marked data-ck="<colour key>" with the theme colour.
  NP.paintLegendKeys = function paintLegendKeys(root) {
    const col = NP.chartColors();
    (root || document).querySelectorAll("[data-ck]").forEach((el) => {
      const c = col[el.dataset.ck];
      if (!c) return;
      if (el.classList.contains("legend-line-dashed")) el.style.borderTopColor = c;
      else el.style.background = c;
    });
  };

  const signedK = (v, dec = 1) => (v === null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(dec)} K`);
  const degC = (v, dec = 1) => (v === null ? "—" : `${v.toFixed(dec)} °C`);

  // History charts end at the present moment, not at the last sample, so the
  // "Now" line is true and a gap shows when samples have stopped coming in.
  const historyEnd = (hist) => {
    const nowTs = Date.now() / 1000;
    return { nowTs, endTs: Math.max(Number(hist[hist.length - 1].ts), nowTs) };
  };

  NP.drawHistoryChart = function drawHistoryChart() {
    const { state } = NP;
    const canvas = document.getElementById("historyCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const hist = state.history || [];
    const isEn = state.lang === "en";
    const col = NP.chartColors();
    NP.paintLegendKeys(document.getElementById("historySeriesToggles"));
    const vis = state.historySeries || {};
    const num = finiteOrNull;
    const host = canvas.parentElement;
    const small = ["offset_s1", "outdoor_temp", "degree_minutes"].filter((k) => vis[k]).length;
    host.style.height = `${230 + small * 86}px`;
    if (hist.length < 2) {
      clearChartPointer(canvas, "historyTooltip");
      const { ctx, w, h } = prepareCanvas(canvas);
      ctx.clearRect(0, 0, w, h);
      return;
    }
    const pts = (key) => hist.map((p) => [Number(p.ts), num(p[key])]);
    const slot = NP.slotSeconds(hist);
    const { nowTs, endTs } = historyEnd(hist);
    const main = [];
    if (vis.supply_temp_s1) main.push({ label: isEn ? "Supply" : "Fram", color: col.supply, width: 2.2, points: pts("supply_temp_s1") });
    if (vis.calc_supply_s1) main.push({ label: isEn ? "Target" : "Börv", color: col.target, width: 1.6, dash: [5, 4], points: pts("calc_supply_s1") });
    if (vis.return_temp) main.push({ label: isEn ? "Return" : "Retur", color: col.ret, width: 2.2, points: pts("return_temp") });

    const panels = [
      { weight: 3, title: isEn ? "Heating system °C" : "Värmesystem °C", unit: "°", minSpan: 8, emptyMin: 20, emptyMax: 40, series: main },
    ];
    if (vis.offset_s1) {
      panels.push({
        weight: 1,
        title: isEn ? "Curve offset (NibePilot) K" : "Kurvjustering (NibePilot) K",
        signed: true,
        includeZero: true,
        minSpan: 2,
        series: [{ label: isEn ? "Offset" : "Just.", color: col.offset, width: 2, type: "step", slot, points: pts("offset_s1"), valueFmt: (v) => signedK(v) }],
      });
    }
    if (vis.outdoor_temp) {
      panels.push({
        weight: 1,
        title: isEn ? "Outdoor °C" : "Ute °C",
        unit: "°",
        minSpan: 4,
        series: [{ label: isEn ? "Out" : "Ute", color: col.outdoor, width: 2, points: pts("outdoor_temp"), valueFmt: (v) => `${v.toFixed(1)}°` }],
      });
    }
    if (vis.degree_minutes) {
      panels.push({
        weight: 1,
        title: isEn ? "Degree minutes" : "Gradminuter",
        includeZero: true,
        minSpan: 60,
        series: [{ label: isEn ? "DM" : "GM", color: col.dm, width: 1.8, points: pts("degree_minutes"), valueFmt: (v) => v.toFixed(0) }],
      });
    }
    main.forEach((s) => (s.valueFmt = (v) => `${v.toFixed(1)}°`));

    // Aux heater: red marks under the main panel where it ran.
    const marks = [];
    if (vis.heater_power) {
      hist.forEach((p, i) => {
        const kw = num(p.heater_power);
        if (kw !== null && kw > 0.05) {
          const next = hist[i + 1];
          marks.push({ t0: Number(p.ts), t1: next ? Number(next.ts) : Number(p.ts) + slot, color: col.heater });
        }
      });
    }

    // Price as background: cheapest / dearest quarter of the window.
    const bands = [];
    if (vis.price_bg) {
      const prices = hist.map((p) => num(p.price)).filter((v) => v !== null).sort((a, b) => a - b);
      if (prices.length >= 8 && prices[prices.length - 1] - prices[0] > 0.05) {
        const q1 = prices[Math.floor(prices.length * 0.25)];
        const q3 = prices[Math.floor(prices.length * 0.75)];
        hist.forEach((p, i) => {
          const pr = num(p.price);
          if (pr === null) return;
          const fill = pr <= q1 ? col.cheapBand : pr >= q3 ? col.expensiveBand : null;
          if (!fill) return;
          const next = hist[i + 1];
          bands.push({ t0: Number(p.ts), t1: next ? Number(next.ts) : Number(p.ts) + slot, fill });
        });
      }
    }

    NP.drawPanels(canvas, {
      t0: Number(hist[0].ts),
      t1: endTs,
      nowTs,
      pastTint: false,
      xMode: Number(state.historyHours || 24) > 24 ? "weekday" : "time",
      panels,
      marks,
      bands,
      tooltipEl: document.getElementById("historyTooltip"),
      tooltip: (ts) => {
        const p = hist[NP.nearestByTs(hist, ts)];
        if (!p) return null;
        const d = new Date(Number(p.ts) * 1000);
        const head = Number(state.historyHours || 24) > 24
          ? `${d.toLocaleDateString(isEn ? "en-GB" : "sv-SE", { weekday: "short", day: "numeric", month: "short" })} ${fmtTime(p.ts)}`
          : fmtTime(p.ts);
        const rows = [`<strong>${NP.escapeHtml(head)}</strong>`];
        rows.push(NP.tipRow(col.supply, isEn ? "Supply" : "Framledning", degC(num(p.supply_temp_s1))));
        rows.push(NP.tipRow(col.target, isEn ? "Target supply" : "Börvärde", degC(num(p.calc_supply_s1)), true));
        rows.push(NP.tipRow(col.ret, isEn ? "Return" : "Retur", degC(num(p.return_temp))));
        rows.push(NP.tipRow(col.offset, isEn ? "Curve offset" : "Kurvjustering", signedK(num(p.offset_s1))));
        rows.push(NP.tipRow(col.outdoor, isEn ? "Outdoor" : "Ute", degC(num(p.outdoor_temp))));
        const dm = num(p.degree_minutes);
        rows.push(NP.tipRow(col.dm, isEn ? "Degree minutes" : "Gradminuter", dm === null ? "—" : dm.toFixed(0)));
        const kw = num(p.heater_power);
        if (kw !== null && kw > 0.05) rows.push(NP.tipRow(col.heater, isEn ? "Aux heater" : "Elpatron", `${kw.toFixed(1)} kW`));
        const pr = num(p.price);
        if (pr !== null) rows.push(NP.tipRow(col.normal, isEn ? "Price" : "Elpris", `${pr.toFixed(2)} kr/kWh`));
        return rows.join("");
      },
    });
  };

  NP.drawIndoorChart = function drawIndoorChart() {
    const { state } = NP;
    const canvas = document.getElementById("indoorChartCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const hist = state.history || [];
    const isEn = state.lang === "en";
    const col = NP.chartColors();
    const num = finiteOrNull;
    NP.paintLegendKeys(canvas.closest(".card"));
    const hasIndoor = hist.some((p) => num(p.indoor_temp_s1) !== null);
    if (hist.length < 2 || !hasIndoor) {
      clearChartPointer(canvas, "indoorChartTooltip");
      const { ctx, w, h } = prepareCanvas(canvas);
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = col.muted;
      ctx.font = "13px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(isEn ? "No indoor sensor data yet" : "Ingen data från innegivare ännu", w / 2, h / 2);
      ctx.textAlign = "left";
      return;
    }
    const target = Number(
      (state.evaluation && state.evaluation.indoor && state.evaluation.indoor.target_s1) ??
        (state.config && state.config.indoor && state.config.indoor.target_s1) ??
        21.0
    );
    const slot = NP.slotSeconds(hist);
    const { nowTs, endTs } = historyEnd(hist);
    const pts = (key) => hist.map((p) => [Number(p.ts), num(p[key])]);
    NP.drawPanels(canvas, {
      t0: Number(hist[0].ts),
      t1: endTs,
      nowTs,
      pastTint: false,
      xMode: Number(state.historyHours || 24) > 24 ? "weekday" : "time",
      panels: [
        {
          weight: 2.4,
          title: isEn ? "Indoor °C" : "Inne °C",
          unit: "°",
          minSpan: 2,
          series: [
            { label: isEn ? "Target" : "Mål", color: col.target, width: 1.6, dash: [5, 4], points: [[Number(hist[0].ts), target], [endTs, target]], valueFmt: (v) => `${v.toFixed(1)}°` },
            { label: isEn ? "Indoor" : "Inne", color: col.supply, width: 2.4, points: pts("indoor_temp_s1"), valueFmt: (v) => `${v.toFixed(1)}°` },
          ],
        },
        {
          weight: 1,
          title: isEn ? "Curve offset (NibePilot) K" : "Kurvjustering (NibePilot) K",
          signed: true,
          includeZero: true,
          minSpan: 2,
          series: [{ label: isEn ? "Offset" : "Just.", color: col.offset, width: 2, type: "step", slot, points: pts("offset_s1"), valueFmt: (v) => signedK(v) }],
        },
      ],
      tooltipEl: document.getElementById("indoorChartTooltip"),
      tooltip: (ts) => {
        const p = hist[NP.nearestByTs(hist, ts)];
        if (!p) return null;
        return (
          `<strong>${NP.escapeHtml(fmtTime(p.ts))}</strong>` +
          NP.tipRow(col.supply, isEn ? "Indoor" : "Inne", degC(num(p.indoor_temp_s1))) +
          NP.tipRow(col.target, isEn ? "Target" : "Mål", degC(target), true) +
          NP.tipRow(col.offset, isEn ? "Curve offset" : "Kurvjustering", signedK(num(p.offset_s1))) +
          NP.tipRow(col.outdoor, isEn ? "Outdoor" : "Ute", degC(num(p.outdoor_temp)))
        );
      },
    });
  };

  NP.drawWeatherChart = function drawWeatherChart() {
    const { state } = NP;
    const canvas = document.getElementById("weatherChartCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const sched = (state.evaluation && state.evaluation.schedule) || [];
    const isEn = state.lang === "en";
    const col = NP.chartColors();
    const num = finiteOrNull;
    NP.paintLegendKeys(canvas.closest(".card"));
    const weatherOn = Boolean(state.config && state.config.weather && state.config.weather.enabled);
    const host = canvas.parentElement;
    host.style.height = weatherOn ? "330px" : "260px";
    const offWrap = document.getElementById("weatherLegendOffset");
    if (offWrap) offWrap.style.display = weatherOn ? "" : "none";
    if (!sched.length) {
      clearChartPointer(canvas, "weatherChartTooltip");
      const { ctx, w, h } = prepareCanvas(canvas);
      ctx.clearRect(0, 0, w, h);
      return;
    }
    const slot = NP.slotSeconds(sched);
    const t0 = Number(sched[0].ts);
    const t1 = Number(sched[sched.length - 1].ts) + slot;
    // The forecast is hourly: with 15-min slots, plot one point per hour
    // (at its middle) so the line is smooth instead of a staircase.
    const forecastPts = [];
    let lastHour = null;
    sched.forEach((s) => {
      const ts = Number(s.ts);
      if (slot < 3600) {
        const hourStart = Math.floor(ts / 3600) * 3600;
        if (hourStart === lastHour) return;
        lastHour = hourStart;
        forecastPts.push([Math.max(t0, Math.min(t1, hourStart + 1800)), num(s.outdoor_forecast)]);
      } else {
        forecastPts.push([ts + slot / 2, num(s.outdoor_forecast)]);
      }
    });
    const panels = [
      {
        weight: 2,
        title: isEn ? "Outdoor forecast °C" : "Uteprognos °C",
        unit: "°",
        minSpan: 4,
        series: [{ label: isEn ? "Out" : "Ute", color: col.outdoor, width: 2.2, points: forecastPts, valueFmt: (v) => `${v.toFixed(1)}°` }],
      },
      {
        weight: 1,
        title: isEn ? "Wind m/s" : "Vind m/s",
        minSpan: 4,
        series: [{ label: isEn ? "Wind" : "Vind", type: "bars", slot, color: col.wind, points: sched.map((s) => [Number(s.ts), num(s.wind_ms)]) }],
      },
    ];
    if (weatherOn) {
      panels.push({
        weight: 1,
        title: isEn ? "Weather adjustment K" : "Väderjustering K",
        signed: true,
        includeZero: true,
        minSpan: 2,
        series: [{ label: isEn ? "Adj." : "Just.", color: col.offset, width: 2, type: "step", slot, points: sched.map((s) => [Number(s.ts), num(s.weather_offset)]), valueFmt: (v) => signedK(v) }],
      });
    }
    NP.drawPanels(canvas, {
      t0,
      t1,
      nowTs: Date.now() / 1000,
      panels,
      tooltipEl: document.getElementById("weatherChartTooltip"),
      tooltip: (ts) => {
        const s = sched[NP.slotAt(sched, ts)];
        if (!s) return null;
        const wind = num(s.wind_ms);
        const sun = num(s.solar_wm2);
        let html =
          `<strong>${NP.escapeHtml(fmtTime(s.ts))}</strong>` +
          NP.tipRow(col.outdoor, isEn ? "Outdoor" : "Ute", degC(num(s.outdoor_forecast))) +
          NP.tipRow(col.wind, isEn ? "Wind" : "Vind", wind === null ? "—" : `${wind.toFixed(1)} m/s`) +
          NP.tipRow(col.target, isEn ? "Sun" : "Sol", sun === null ? "—" : `${sun.toFixed(0)} W/m²`);
        if (weatherOn) html += NP.tipRow(col.offset, isEn ? "Weather adjustment" : "Väderjustering", signedK(num(s.weather_offset)));
        return html;
      },
    });
  };

  NP.drawScheduleChart = function drawScheduleChart() {
    const { state, fmt, hwModeName, t } = NP;
    const canvas = document.getElementById("scheduleCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const sched = (state.evaluation && state.evaluation.schedule) || [];
    const isEn = state.lang === "en";
    const col = NP.chartColors();
    const num = finiteOrNull;
    NP.paintLegendKeys(canvas.closest(".card"));
    canvas.parentElement.style.height = "320px";
    if (!sched.length) {
      clearChartPointer(canvas, "scheduleTooltip");
      const { ctx, w, h } = prepareCanvas(canvas);
      ctx.clearRect(0, 0, w, h);
      return;
    }
    const slot = NP.slotSeconds(sched);
    const t0 = Number(sched[0].ts);
    const t1 = Number(sched[sched.length - 1].ts) + slot;
    // P3-12: price_unknown slots (fabricated 0.85 kr/kWh) are never drawn as bars.
    const priceOf = (s) => (s.price_unknown === true ? null : num(s.price));
    const barColor = (i) => {
      const lvl = sched[i].price_level;
      return lvl === "cheap" ? col.cheap : lvl === "expensive" ? col.expensive : col.normal;
    };
    NP.drawPanels(canvas, {
      t0,
      t1,
      nowTs: Date.now() / 1000,
      panels: [
        {
          weight: 2,
          title: isEn ? "Electricity price kr/kWh" : "Elpris kr/kWh",
          minSpan: 0.5,
          series: [{ label: isEn ? "Price" : "Elpris", type: "bars", slot, barColor, missingColor: col.normal, points: sched.map((s) => [Number(s.ts), priceOf(s)]) }],
        },
        {
          weight: 1,
          title: isEn ? "Planned curve offset K" : "Planerad kurvjustering K",
          signed: true,
          includeZero: true,
          minSpan: 2,
          series: [{ label: isEn ? "Plan" : "Plan", color: col.offset, width: 2.2, type: "step", slot, points: sched.map((s) => [Number(s.ts), num(s.planned_offset_s1)]), valueFmt: (v) => signedK(v) }],
        },
      ],
      tooltipEl: document.getElementById("scheduleTooltip"),
      tooltip: (ts) => {
        const item = sched[NP.slotAt(sched, ts)];
        if (!item) return null;
        const pv = priceOf(item);
        const lvl = item.price_level === "cheap" ? (isEn ? "cheap" : "billig") : item.price_level === "expensive" ? (isEn ? "expensive" : "dyr") : isEn ? "normal" : "normal";
        const hwText = `${hwModeName(item.hw_mode_code)}${item.hw_target_temp > 0 ? ` (${fmt(item.hw_target_temp, 0)} °C)` : ""}`;
        return (
          `<strong>${NP.escapeHtml(fmtTime(item.ts))}</strong>` +
          NP.tipRow(barColor(sched.indexOf(item)), isEn ? `Price (${lvl})` : `Elpris (${lvl})`, pv === null ? t("sched_price_unknown") : `${pv.toFixed(2)} kr/kWh`) +
          NP.tipRow(col.offset, isEn ? "Planned offset" : "Planerad justering", signedK(num(item.planned_offset_s1))) +
          NP.tipRow(col.target, isEn ? "Hot water" : "Varmvatten", hwText) +
          NP.tipRow(col.outdoor, isEn ? "Outdoor" : "Ute", degC(num(item.outdoor_forecast)))
        );
      },
    });
  };

  // ==================================================================
  // Long-term daily history (multi-year SQLite): temperatures + run hours
  // ==================================================================
  NP.drawDailyHistoryChart = function drawDailyHistoryChart() {
    const { state } = NP;
    const canvas = document.getElementById("dailyHistoryCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const days = (state.dailyHistory && state.dailyHistory.days) || [];
    const isEn = state.lang === "en";
    const col = NP.chartColors();
    const num = finiteOrNull;
    canvas.parentElement.style.height = "330px";
    if (!days.length) {
      clearChartPointer(canvas, "dailyHistoryTooltip");
      const { ctx, w, h } = prepareCanvas(canvas);
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = col.muted;
      ctx.font = "13px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(isEn ? "Collecting daily history..." : "Samlar in dygnsdata...", w / 2, h / 2);
      ctx.textAlign = "left";
      return;
    }
    const prof = (state.config && state.config.pump_profile) || {};
    const ground = (prof.pump_type || "ground") === "ground";
    const hasHole2 = ground && Number(prof.boreholes || 1) >= 2 && days.some((d) => num(d.brine_in_2_avg) !== null);
    const dayStart = days.map((d) => Date.parse(`${d.day}T00:00:00`) / 1000);
    const DAY = 86400;
    // Line points at midday; a missing day breaks the line.
    const linePts = (key) => {
      const out = [];
      days.forEach((d, i) => {
        if (i > 0 && dayStart[i] - dayStart[i - 1] > 1.5 * DAY) out.push([dayStart[i - 1] + DAY, null]);
        out.push([dayStart[i] + DAY / 2, num(d[key])]);
      });
      return out;
    };
    const deg = (v) => `${v.toFixed(1)}°`;
    const tempSeries = [];
    if (ground) {
      tempSeries.push({ label: isEn ? "Brine in" : "KB in", color: col.ret, width: 2.2, points: linePts("brine_in_avg"), valueFmt: deg });
      tempSeries.push({ label: isEn ? "Brine out" : "KB ut", color: col.supply, width: 2, points: linePts("brine_out_avg"), valueFmt: deg });
      if (hasHole2) tempSeries.push({ label: isEn ? "Hole 2 in" : "Hål 2 in", color: col.ret, width: 1.8, dash: [5, 4], points: linePts("brine_in_2_avg"), valueFmt: deg });
    } else {
      tempSeries.push({ label: isEn ? "Supply" : "Fram", color: col.supply, width: 2.2, points: linePts("supply_avg"), valueFmt: deg });
    }
    tempSeries.push({ label: isEn ? "Out" : "Ute", color: col.outdoor, width: 1.8, points: linePts("outdoor_avg"), valueFmt: deg });

    const runPts = days.map((d, i) => [dayStart[i], Math.min(24, Number(d.heating_hours || 0) + Number(d.hotwater_hours || 0))]);
    const auxPts = days.map((d, i) => {
      const v = Number(d.heater_hours || 0);
      return [dayStart[i], v > 0.05 ? Math.min(24, v) : null];
    });

    const legEl = document.getElementById("dailyChartLegend");
    if (legEl) {
      const key = (ck, label, dashed) =>
        `<span class="legend-item"><span class="${dashed ? "legend-line-dashed" : "legend-line"}" data-ck="${ck}"></span>${NP.escapeHtml(label)}</span>`;
      const sw = (ck, label) => `<span class="legend-item"><span class="legend-swatch" data-ck="${ck}"></span>${NP.escapeHtml(label)}</span>`;
      const items = [];
      if (ground) {
        items.push(key("ret", isEn ? "Brine in (avg)" : "KB in (snitt)"));
        items.push(key("supply", isEn ? "Brine out (avg)" : "KB ut (snitt)"));
        if (hasHole2) items.push(key("ret", isEn ? "Hole 2 in" : "Hål 2 in", true));
      } else {
        items.push(key("supply", isEn ? "Supply (avg)" : "Framledning (snitt)"));
      }
      items.push(key("outdoor", isEn ? "Outdoor (avg)" : "Ute (snitt)"));
      items.push(sw("runBar", isEn ? "Compressor hours" : "Kompressortimmar"));
      items.push(sw("heater", isEn ? "Aux heater hours" : "Elpatrontimmar"));
      legEl.innerHTML = items.join("");
      NP.paintLegendKeys(legEl);
    }

    NP.drawPanels(canvas, {
      t0: dayStart[0],
      t1: dayStart[dayStart.length - 1] + DAY,
      xMode: "date",
      nowTs: Date.now() / 1000,
      pastTint: false,
      panels: [
        { weight: 2, title: isEn ? "Daily average °C" : "Dygnsmedel °C", unit: "°", minSpan: 6, series: tempSeries },
        {
          weight: 1,
          title: isEn ? "Run hours per day" : "Drifttimmar per dygn",
          unit: "h",
          fixed: { min: 0, max: 24 },
          series: [
            { label: isEn ? "Compressor" : "Kompressor", type: "bars", slot: DAY, color: col.runBar, points: runPts },
            { label: isEn ? "Aux heater" : "Elpatron", type: "bars", slot: DAY, color: col.heater, points: auxPts },
          ],
        },
      ],
      tooltipEl: document.getElementById("dailyHistoryTooltip"),
      tooltip: (ts) => {
        let idx = -1;
        for (let i = 0; i < days.length; i++) if (dayStart[i] <= ts) idx = i;
        if (idx < 0 || ts > dayStart[idx] + DAY) return null;
        const d = days[idx];
        const f = (v, dec = 1) => (num(v) === null ? "—" : Number(v).toFixed(dec));
        let html = `<strong>${NP.escapeHtml(d.day)}</strong>`;
        html += NP.tipRow(col.outdoor, isEn ? "Outdoor avg / min" : "Ute snitt / min", `${f(d.outdoor_avg)} / ${f(d.outdoor_min)} °C`);
        if (ground) {
          html += NP.tipRow(col.ret, isEn ? "Brine in avg / min" : "KB in snitt / min", `${f(d.brine_in_avg)} / ${f(d.brine_in_min)} °C`);
          html += NP.tipRow(col.supply, isEn ? "Brine out avg / min" : "KB ut snitt / min", `${f(d.brine_out_avg)} / ${f(d.brine_out_min)} °C`);
          if (hasHole2 && num(d.brine_in_2_avg) !== null) html += NP.tipRow(col.ret, isEn ? "Hole 2 in / out" : "Hål 2 in / ut", `${f(d.brine_in_2_avg)} / ${f(d.brine_out_2_avg)} °C`, true);
          html += NP.tipRow(col.target, "ΔT KB / VB", `${f(d.kb_dt_avg)} / ${f(d.vb_dt_avg)} K`);
        } else {
          html += NP.tipRow(col.supply, isEn ? "Supply avg" : "Framledning snitt", `${f(d.supply_avg)} °C`);
          html += NP.tipRow(col.target, "ΔT VB", `${f(d.vb_dt_avg)} K`);
        }
        html += NP.tipRow(col.runBar, isEn ? "Heating / hot water" : "Värme / varmvatten", `${f(d.heating_hours)} / ${f(d.hotwater_hours)} h`);
        if (Number(d.heater_hours || 0) > 0.05 || num(d.heater_kwh) !== null) {
          const kwh = num(d.heater_kwh) !== null ? ` · ${f(d.heater_kwh)} kWh` : "";
          html += NP.tipRow(col.heater, isEn ? "Aux heater" : "Elpatron", `${f(d.heater_hours)} h${kwh}`);
        }
        html += NP.tipRow(col.target, isEn ? "Compressor starts" : "Kompressorstarter", String(Number(d.compressor_starts || 0)));
        if (num(d.price_avg) !== null) html += NP.tipRow(col.normal, isEn ? "Price avg / run" : "Elpris snitt / drift", `${f(d.price_avg, 2)} / ${f(d.price_run_avg, 2)} kr`);
        return html;
      },
    });
  };
})();
