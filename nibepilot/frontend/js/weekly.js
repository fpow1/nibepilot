/* NibePilot weekly report card (v1.9.22): preview, on/off and "send now". */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});

  // The report is Markdown for Home Assistant; here it is shown as plain
  // text lines (bold markers stripped), never as HTML.
  function renderPreview(rep) {
    const box = document.getElementById("weeklyReportPreview");
    if (!box) return;
    box.textContent = "";
    const title = document.createElement("div");
    title.className = "weekly-title";
    title.textContent = rep.title || "";
    box.appendChild(title);
    String(rep.message || "")
      .split("\n")
      .filter((l) => l.trim())
      .forEach((line) => {
        const row = document.createElement("div");
        const bullet = line.startsWith("- ");
        row.className = bullet ? "weekly-line weekly-bullet" : "weekly-line";
        row.textContent = (bullet ? line.slice(2) : line).replace(/\*\*/g, "");
        box.appendChild(row);
      });
  }

  function syncToggle() {
    const cb = document.getElementById("weeklyReportEnabled");
    const cfg = NP.state && NP.state.config;
    if (cb && cfg) cb.checked = cfg.weekly_report_enabled !== false;
    const btn = document.getElementById("btnWeeklySend");
    if (btn) btn.disabled = !(NP.state && NP.state.haInfo && NP.state.haInfo.connected);
  }

  NP.refreshWeeklyReport = async function refreshWeeklyReport() {
    syncToggle();
    try {
      renderPreview(await NP.api("weekly_report"));
    } catch (_) {
      /* preview is optional */
    }
  };

  document.addEventListener("DOMContentLoaded", () => {
    const cb = document.getElementById("weeklyReportEnabled");
    if (cb) {
      cb.addEventListener("change", async () => {
        const res = await NP.api("config", "POST", { weekly_report_enabled: cb.checked });
        if (res && res.config) {
          NP.state.config.weekly_report_enabled = res.config.weekly_report_enabled;
          if (NP.state.savedConfigSnapshot) NP.state.savedConfigSnapshot.weekly_report_enabled = res.config.weekly_report_enabled;
        }
        NP.showToast(NP.t(cb.checked ? "weekly_on_toast" : "weekly_off_toast"));
      });
    }
    const btn = document.getElementById("btnWeeklySend");
    if (btn) {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          const rep = await NP.api("weekly_report/send", "POST", {});
          if (rep && rep.sent) {
            renderPreview(rep);
            NP.showToast(NP.t("weekly_sent_toast"));
          } else {
            NP.showToast(NP.t("weekly_send_failed"));
          }
        } catch (_) {
          NP.showToast(NP.t("weekly_send_failed"));
        } finally {
          syncToggle();
        }
      });
    }
  });
})();
