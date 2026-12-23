/* NibePilot direct pump settings on the curve page (split from app.js in v1.9.22) */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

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
    const isEn = state.lang === "en";
    const s1Suffix = systemsCount > 1 ? " S1" : "";

    const tiles = [
      {
        key: "heat_curve_s1",
        title: `${t("dial_curve_s1")}${s1Suffix}`,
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
        title: `${t("dial_offset_s1")}${s1Suffix}`,
        val: ps.base_offset_s1 ?? 0,
        step: stepSize,
        min: -10,
        max: 10,
        digits: stepSize < 1 ? 1 : 0,
        unit: "K",
        plusSign: true,
        hint: t("dial_offset_hint"),
        liveKey: "current_offset_s1",
      },
      {
        key: "stop_heating_outdoor_c",
        title: t("dial_stop_heat"),
        val: ps.stop_heating_outdoor_c ?? 17,
        step: 1,
        min: 5,
        max: 30,
        digits: 0,
        unit: "°C",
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
        unit: "°C",
        hint: t("dial_stop_add_hint"),
      },
      {
        key: "min_supply_s1_c",
        title: `${t("dial_min_supply")}${s1Suffix}`,
        val: ps.min_supply_s1_c ?? 20,
        step: 1,
        min: 10,
        max: 50,
        digits: 0,
        unit: "°C",
        hint: t("dial_min_supply_hint"),
      },
      {
        key: "max_supply_s1_c",
        title: `${t("dial_max_supply")}${s1Suffix}`,
        val: ps.max_supply_s1_c ?? 55,
        step: 1,
        min: 25,
        max: 80,
        digits: 0,
        unit: "°C",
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
          unit: "K",
          plusSign: true,
          hint: t(`dial_offset_s${z}_hint`),
          liveKey: `current_offset_s${z}`,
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

    // Del I: show lock explanation ONCE above the cards, never inside each card.
    const lockNoteEl = document.getElementById("directPumpLockNote");
    if (lockNoteEl) {
      const pumpTiles = tiles.filter((it) => it.manualKey);
      const lockedTiles = pumpTiles.filter((it) => it.lock);
      if (lockedTiles.length > 0) {
        const reasons = Array.from(new Set(lockedTiles.map((it) => it.lock))).join(" · ");
        if (lockedTiles.length < pumpTiles.length) {
          const names = lockedTiles.map((it) => it.title).join(", ");
          lockNoteEl.textContent = isEn
            ? `Locked (${names}): ${reasons}`
            : `Låsta (${names}): ${reasons}`;
        } else {
          lockNoteEl.textContent = reasons;
        }
        lockNoteEl.hidden = false;
      } else {
        lockNoteEl.textContent = "";
        lockNoteEl.hidden = true;
      }
    }

    const container = document.getElementById("directPumpControls");
    container.innerHTML = tiles
      .map((item) => {
        const num = Number(item.val);
        const sign = item.plusSign && num > 0 ? "+" : (num < 0 ? "\u2212" : "");
        const absTxt = Math.abs(num).toFixed(item.digits);
        const dispNum = `${sign}${isEn ? absTxt : absTxt.replace(".", ",")}`;
        const dis = item.lock ? " disabled" : "";
        const tel = state.telemetry || {};
        const liveV = item.liveKey ? tel[item.liveKey] : null;
        let footHtml;
        if (item.manualKey) {
          footHtml = `<span class="pump-tag">${escapeHtml(t("dial_pump_tag"))}</span>`;
        } else {
          const livePart =
            liveV !== null && liveV !== undefined && Number.isFinite(Number(liveV))
              ? (() => {
                  const lv = Number(liveV);
                  const lSign = lv > 0 ? "+" : (lv < 0 ? "\u2212" : "");
                  const lAbs = Math.abs(lv).toFixed(item.digits);
                  const lNum = `${lSign}${isEn ? lAbs : lAbs.replace(".", ",")}`;
                  return `<span>${escapeHtml(isEn ? `In pump: ${lNum} K` : `I pumpen: ${lNum} K`)}</span>`;
                })()
              : "";
          footHtml = `<span class="pump-tag">NIBEPILOT</span>${livePart}`;
        }
        return `
        <div class="dial-tile${item.manualKey ? " dial-tile-pump" : ""}${item.lock ? " is-locked" : ""}">
          <div class="dial-tile-head">
            <span class="dial-tile-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</span>
          </div>
          <div class="dial-tile-body">
            <span class="dial-big-value">${escapeHtml(dispNum)}${item.unit ? `<small>${escapeHtml(item.unit)}</small>` : ""}</span>
            <div class="stepper-capsule">
              <button type="button" class="step-btn" data-ps-key="${escapeHtml(item.key)}" data-ps-delta="${-item.step}" data-ps-min="${item.min}" data-ps-max="${item.max}"${dis}>−</button>
              <span class="step-divider"></span>
              <button type="button" class="step-btn" data-ps-key="${escapeHtml(item.key)}" data-ps-delta="${item.step}" data-ps-min="${item.min}" data-ps-max="${item.max}"${dis}>+</button>
            </div>
          </div>
          <div class="dial-tile-hint">${escapeHtml(item.hint)}</div>
          <div class="dial-tile-foot">${footHtml}</div>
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
          const fmtV = (v) => `${Number(v).toFixed(tile.digits || 0)}${tile.unit ? ` ${tile.unit}` : ""}`;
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

  NP.renderDirectPumpControls = renderDirectPumpControls;
})();
