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
    if (POWER_KEYS.has(entKey)) {
      return isPowerEntity;
    }
    if (ROOM_TEMP_KEYS.has(entKey)) {
      return (e) => {
        if (!e || e.domain !== "sensor") return false;
        if (isTemperatureEntity(e)) return true;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        return /temp|aqara|\brum\b|room|\binne\b|indoor/.test(txt);
      };
    }
    if (PUMP_TEMP_KEYS.has(entKey)) {
      return (e) => {
        if (!e || e.domain !== "sensor") return false;
        if (isTemperatureEntity(e)) return true;
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        return /\bbt\d|temp|framledning|retur|supply|return|brine|outdoor|hot.*water|varmvatten|400\d\d|300\d\d/.test(txt);
      };
    }
    if (WRITE_NUMERIC_KEYS.has(entKey)) {
      return (e) => e && (e.domain === "number" || e.domain === "input_number");
    }
    if (entKey === "hotwater_demand_mode") {
      return (e) => e && e.domain === "select";
    }
    if (entKey === "hotwater_temp_lux") {
      return (e) =>
        e && ["switch", "button", "select", "number", "input_boolean"].includes(e.domain);
    }
    if (entKey === "allow_heating_switch") {
      return (e) => e && ["switch", "select", "input_boolean"].includes(e.domain);
    }
    if (entKey === "fan_speed_mode") {
      return (e) => e && (e.domain === "select" || e.domain === "number");
    }
    if (entKey === "alarm_number") {
      return (e) => e && (e.domain === "binary_sensor" || e.domain === "sensor");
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
        if (!e || e.domain !== "sensor") return false;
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
        if (!e || e.domain !== "sensor") return false;
        if (getEntityDeviceClass(e) === "carbon_dioxide") return true;
        const unit = String(e.unit || "").toLowerCase();
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        return unit === "ppm" || /co2|carbon_dioxide|koldioxid/.test(txt);
      };
    }
    if (entKey === "humidity_sensor") {
      return (e) => {
        if (!e || e.domain !== "sensor") return false;
        if (getEntityDeviceClass(e) === "humidity") return true;
        const unit = String(e.unit || "").toLowerCase();
        const txt = `${e.entity_id || ""} ${e.friendly_name || ""}`.toLowerCase();
        return unit === "%" || /humidity|fukt/.test(txt);
      };
    }
    return (e) =>
      e && ["sensor", "number", "select", "switch", "binary_sensor"].includes(e.domain);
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
    const recommendedAll = catalog.filter(filterFn);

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
          return `
            <div class="${cls}" role="option" aria-selected="${isSelected ? "true" : "false"}" data-picker-eid="${escapeHtml(e.entity_id)}" data-picker-idx="${idx}">
              <div class="ent-picker-item-top">
                <span class="ent-picker-name">${escapeHtml(e.friendly_name || e.entity_id)}</span>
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

  function selectEntityId(eid) {
    if (!activeInput) return;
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
})();
