/* NibePilot report card: preview, frequency (off/weekly/monthly, v1.9.23) and "send now". */
(function () {
  "use strict";

  const NP = (window.NibePilot = window.NibePilot || {});
  let lastReport = null;

  // The report is Markdown for Home Assistant; here it is shown as plain
  // text lines (bold markers stripped), never as HTML.
  function renderPreview(rep) {
    lastReport = rep || null;
    const box = document.getElementById("weeklyReportPreview");
    if (!box) return;
    box.textContent = "";
    const title = document.createElement("div");
    title.className = "weekly-title";
    title.textContent = (rep && rep.title) || "";
    box.appendChild(title);
    String((rep && rep.message) || "")
      .split("\n")
      .filter((l) => l.trim())
      .forEach((line) => {
        const row = document.createElement("div");
        const bullet = line.startsWith("- ");
        row.className = bullet ? "weekly-line weekly-bullet" : "weekly-line";
        row.textContent = (bullet ? line.slice(2) : line).replace(/\*\*/g, "");
        box.appendChild(row);
      });
    const nextText = (rep && rep.next_report_text) || "";
    const sel = document.getElementById("reportFrequency");
    const isOff = sel && sel.value === "off";
    if (nextText && !isOff) {
      const nextEl = document.createElement("div");
      nextEl.className = "weekly-next-note";
      nextEl.textContent = nextText;
      box.appendChild(nextEl);
    }
    syncToggle();
  }

  function syncToggle() {
    const sel = document.getElementById("reportFrequency");
    const cfg = NP.state && NP.state.config;
    if (sel && cfg) {
      let freq = cfg.report_frequency;
      if (!["off", "weekly", "monthly"].includes(freq)) freq = "weekly";
      sel.value = freq;
    }
    const btn = document.getElementById("btnWeeklySend");
    const off = sel && sel.value === "off";
    const insufficient = Boolean(lastReport && lastReport.insufficient_data);
    if (btn) {
      btn.disabled = off || insufficient || !(NP.state && NP.state.haInfo && NP.state.haInfo.connected);
      btn.title = insufficient && lastReport && lastReport.message ? lastReport.message : "";
    }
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
    const sel = document.getElementById("reportFrequency");
    if (sel) {
      sel.addEventListener("change", async () => {
        const res = await NP.api("config", "POST", { report_frequency: sel.value });
        if (res && res.config) {
          NP.state.config.report_frequency = res.config.report_frequency;
          if (NP.state.savedConfigSnapshot) NP.state.savedConfigSnapshot.report_frequency = res.config.report_frequency;
        }
        NP.showToast(NP.t(`report_freq_toast_${sel.value}`));
        NP.refreshWeeklyReport();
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
