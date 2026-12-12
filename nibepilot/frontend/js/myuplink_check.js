/* NibePilot v1.9.24: can NibePilot control this pump through myUplink?
 *
 * myUplink only offers a pump point as a Home Assistant number entity when
 * the cloud marks it writable (depends on model, manufacturer and sometimes
 * a subscription). The backend looks for the "Heating offset climate
 * system 1" number (point 3671 on S, 47011 on F) in HA's entity registry,
 * read only. This file shows the result in the myUplink connection box:
 *   writable -> one click to map it and switch on the beta (after the warning)
 *   disabled -> how to enable the entity in Home Assistant
 *   none     -> monitoring only, local connection recommended + guide link
 *   unknown  -> the plain beta switch, as before
 */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});
  const GUIDE = "https://github.com/fpow1/nibepilot/blob/main/docs/anslutning.md";
  NP.GUIDE_MODBUS_URL = `${GUIDE}#modbus-tcp-s-serie`;
  NP.GUIDE_MYUPLINK_URL = `${GUIDE}#myuplink`;
  NP.GUIDE_NIBEGW_URL = `${GUIDE}#nibegw`;
  const TTL_MS = 60 * 1000;
  let cache = null;
  let cacheAt = 0;
  let inFlight = null;

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function link(href, text) {
    const a = el("a", "", text);
    a.href = href;
    a.target = "_blank";
    a.rel = "noopener";
    return a;
  }

  function render(res, series) {
    const { t } = NP;
    const box = document.getElementById("muControlCheck");
    const wrap = document.getElementById("muBetaToggleWrap");
    if (!box) return;
    box.textContent = "";
    const st = (res && res.status) || "unknown";
    box.dataset.status = st;
    // Beta on/off and the mapping follow the current config, not the
    // cached check, so a change shows at once.
    const cfg = (NP.state && NP.state.config) || {};
    const betaOn = Boolean(cfg.pump_profile && cfg.pump_profile.myuplink_control_beta);
    const mapped = String((cfg.entities && cfg.entities.curve_offset_s1) || "") === String((res && res.entity_id) || "-");
    // The beta switch itself is shown only where it can work, or when the
    // check could not run (then the user decides, as before).
    const showToggle = st === "unknown" || (st === "writable" && betaOn);
    if (wrap) wrap.style.display = showToggle ? "" : "none";

    if (st === "writable") {
      box.appendChild(el("div", "mu-check-title is-ok", t("mu_check_ok_title")));
      const p = el("div", "mu-check-text", t("mu_check_ok_text"));
      box.appendChild(p);
      box.appendChild(el("code", "mu-check-entity", res.entity_id));
      if (!betaOn) {
        const btn = el("button", "btn btn-primary mu-check-btn", t("mu_check_enable"));
        btn.type = "button";
        btn.addEventListener("click", () => enable(res, btn));
        box.appendChild(btn);
      } else if (!mapped) {
        box.appendChild(el("div", "mu-check-text", t("mu_check_remap")));
      }
    } else if (st === "disabled") {
      box.appendChild(el("div", "mu-check-title is-warn", t("mu_check_disabled_title")));
      box.appendChild(el("div", "mu-check-text", t("mu_check_disabled_text")));
      box.appendChild(el("code", "mu-check-entity", res.entity_id));
    } else if (st === "none") {
      box.appendChild(el("div", "mu-check-title", t("mu_check_none_title")));
      box.appendChild(el("div", "mu-check-text", t(series === "f_series" ? "mu_check_none_text_f" : "mu_check_none_text_s")));
      const row = el("div", "mu-check-text");
      row.appendChild(document.createTextNode("📘 "));
      row.appendChild(
        series === "f_series"
          ? link(NP.GUIDE_NIBEGW_URL, t("guide_nibegw_link"))
          : link(NP.GUIDE_MODBUS_URL, t("guide_modbus_link")),
      );
      box.appendChild(row);
    } else {
      box.appendChild(el("div", "mu-check-text", t("mu_check_unknown")));
    }
  }

  async function enable(res, btn) {
    const { state, t, api, deepClone, showToast } = NP;
    const ok = await NP.confirmMyuplinkBeta();
    if (!ok) return;
    btn.disabled = true;
    try {
      const out = await api("config", "POST", {
        entities: { curve_offset_s1: res.entity_id },
        pump_profile: { myuplink_control_beta: true },
      });
      if (out && out.config) {
        state.config = out.config;
        state.savedConfigSnapshot = deepClone(out.config);
      }
      cache = null;
      showToast(t("mu_check_enabled_toast"));
      NP.renderFormsFromConfig();
      NP.renderAll();
    } catch (err) {
      console.warn("myUplink beta enable failed:", err);
      showToast(t("mu_check_enable_failed"));
      btn.disabled = false;
    }
  }

  NP.refreshMyuplinkCheck = function refreshMyuplinkCheck(series) {
    const fresh = cache && Date.now() - cacheAt < TTL_MS;
    // Draw what is known right away; the cache follows the saved config
    // (beta on/off, mapping), so re-read it after a change.
    if (cache) render(cache, series);
    if (fresh || inFlight) return;
    inFlight = NP.api("myuplink_control_check")
      .then((res) => {
        cache = res;
        cacheAt = Date.now();
        render(res, series);
      })
      .catch(() => render({ status: "unknown" }, series))
      .finally(() => {
        inFlight = null;
      });
  };
})();
