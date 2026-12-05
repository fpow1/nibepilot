# NibePilot – Dokumentation / Documentation

Hur pumpen kopplas in: [NibeGW och Modbus](https://www.home-assistant.io/integrations/nibe_heatpump/) (gateway: [ESPHome NibeGW](https://github.com/elupus/esphome-nibe)) eller [myUplink](https://www.home-assistant.io/integrations/myuplink/). Manual för entiteter och husets givare: [docs/manual.md](https://github.com/fpow1/nibepilot/blob/main/docs/manual.md). Kort anslutningsöversikt: [docs/anslutning.md](https://github.com/fpow1/nibepilot/blob/main/docs/anslutning.md). Moduler och formler: [docs/moduler.md](https://github.com/fpow1/nibepilot/blob/main/docs/moduler.md).

## Svenska

### Kom igång på 2 minuter
1. **Anslut värmepumpen i Home Assistant:**
   - **NibeGW / Modbus (lokalt):** lägg till [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) och aktivera entiteterna i tabellen nedan. NibeGW byggs enklast med [ESPHome](https://github.com/elupus/esphome-nibe).
   - **myUplink (moln / distans):** lägg till [myUplink](https://www.home-assistant.io/integrations/myuplink/). Skrivning kräver Premium (*Ändra inställningar*).
2. **Installera & Starta** tillägget och slå på **Visa i sidopanelen**.
3. Öppna **NibePilot** i Home Assistants sidomeny.
4. Gå till **System & Entiteter** (eller följ **Startguiden**), välj **Anslutning** (*NibeGW / Modbus* eller *myUplink*), pumptyp (*Bergvärme*, *Frånluft* eller *Luft/Vatten*), kompressortyp (*On/Off* eller *Inverter*), antal klimatsystem (`1–4`) samt ditt elområde (`SE1–SE4`, `NO1`, `DK1`, `FI`), och klicka **Sök & fyll i Nibe-entiteter automatiskt** + **Spara ändringar**.

### Vilka entiteter ska aktiveras i Home Assistants *Nibe Heat Pump* (NibeGW)?
Gå till **Inställningar → Enheter och tjänster → Nibe Heat Pump → [din värmepump]** (t.ex. F1245 / F1145 / F1255). Klicka på **"+ X entiteter visas inte"** under **Diagnostik** och **Konfiguration** (eller gå till **Inställningar → Enheter och tjänster → Entiteter**, filtrera på din Nibe-enhet och välj att visa avaktiverade entiteter). Aktivera följande:

#### Under `Diagnostik` (15 sensorer – för avläsning, larm & översikt)
| Namn i Home Assistant | Exakt `entity_id` (NibeGW) | Funktion i NibePilot |
| :--- | :--- | :--- |
| `BT1 Outdoor Temperature` | `sensor.bt1_outdoor_temperature_40004` | Utetemperatur *(ej `BT1 Average`)* |
| `BT2 Supply temp S1` | `sensor.bt2_supply_temp_s1_40008` | Framledning S1 |
| `EB100-EP14-BT3 Return temp` | `sensor.eb100_ep14_bt3_return_temp_40012` | Returledning |
| `Calc. Supply S1` | `sensor.calc_supply_s1_43009` | Beräknad framledning S1 |
| `EB100-EP14-BT10 Brine In Temp` | `sensor.eb100_ep14_bt10_brine_in_temp_40015` | Köldbärare In *(Bergvärme)* |
| `EB100-EP14-BT11 Brine Out Temp` | `sensor.eb100_ep14_bt11_brine_out_temp_40016` | Köldbärare Ut *(Bergvärme)* |
| `BT7 HW Top` | `sensor.bt7_hw_top_40013` | Varmvatten Topp |
| `BT6 HW Load` | `sensor.bt6_hw_load_40014` | Varmvatten Laddning |
| `Degree Minutes (16 bit)` | `sensor.degree_minutes_16_bit_43005` | Gradminuter (läses) |
| `Compressor State EP14` | `sensor.compressor_state_ep14_43427` | Kompressorstatus PÅ/AV *(On/Off)* |
| `Supply Pump Speed EP14` | `sensor.supply_pump_speed_ep14_43437` | GP1 Värmebärarpump (%) |
| `EP14-GP2 Brine Pump Status EP14` | `sensor.ep14_gp2_brine_pump_status_ep14_43439` | GP2 Köldbärarpump (%) *(Bergvärme)* |
| `Int. el.add. Power` | `sensor.int_el_add_power_43084` | Tillsatseffekt / Elpatron (kW) |
| `Prio` | `sensor.prio_43086` | Prioritet / Växelventil (Värme / VV) |
| `Alarm` | `sensor.alarm_45001` | Larmstatus på pannan (visar röd varningsbanner vid larm) |

*(För Inverter-pump: aktivera även `Compressor Frequency, Actual` (`43136`). För Frånluft/FLM: `BT20 Exhaust air temp. 1` (`40025`) & `BT21 Vented air temp. 1` (`40026`). För Luft/Vatten: `EB100-BT16 Evaporator temp` (`40020`).)*

#### Under `Konfiguration` (9 reglage – för styrning & varmvatten)
| Namn i Home Assistant | Exakt `entity_id` (NibeGW) | Funktion i NibePilot |
| :--- | :--- | :--- |
| `Heat Curve S1` *(oftast redan PÅ)* | `number.heat_curve_s1_47007` | Värmekurva S1 |
| `Heat Offset S1` *(oftast redan PÅ)* | `number.heat_offset_s1_47011` | **Kurvjustering S1** *(huvudstyrning)* |
| `Degree Minutes (16 bit)` | `number.degree_minutes_16_bit_43005` | Gradminuter skrivbar *(snabbstart/elspetsvakt)* |
| `Stop Temperature Heating` | `number.stop_temperature_heating_47375` | Stopp av värme / Sommargräns |
| `Stop Temperature Additive` | `number.stop_temperature_additive_47376` | Stopp av tillsats / Elpatron |
| `Allow Heating` | `switch.allow_heating_47371` | Sommarläge – stäng av värme helt |
| `Hot water comfort mode` | `select.hot_water_comfort_mode_47041` | Varmvattenläge (Ekonomi / Normal / Lyx) |
| `Temporary Lux` | `select.temporary_lux_48132` | Knappen **Starta Extra Varmvatten** |
| `Period HW` | `number.period_hw_47134` | VV-blockering vid högt elpris *(VV-AI)* |
| `Stop temperature HW Economy` *(valfri)* | `number.stop_temperature_hw_economy_47049` | VV stopptemp Ekonomi *(VV-AI)* |
| `Stop temperature HW Normal` *(valfri)* | `number.stop_temperature_hw_normal_47048` | VV stopptemp Normal *(VV-AI)* |
| `Stop temperature HW Luxury` *(valfri)* | `number.stop_temperature_hw_luxury_47047` | VV stopptemp Lyx *(VV-AI)* |
| `DM start heating` *(valfri)* | `number.dm_start_heating_47206` | Verklig start-GM (läses av kompressorrådgivaren) |

> **Tips:** Efter att du aktiverat entiteterna tar det ca 30 sekunder för Home Assistant att ladda om Nibe-integrationen och läsa in värdena. Gå sedan till **NibePilot → System & Entiteter** och klicka **Sök & fyll i Nibe-entiteter automatiskt** + **Spara ändringar**.

### Inbyggda säkerhetsskydd
- **Central säkerhetsmotor & Single-writer-skydd:** Slå på **Single-writer-skydd** under *Värmekurva & Läge → Säkerhetsgränser* så länge en annan styrning (t.ex. NibePi) är aktiv – då blockeras alla skrivningar från NibePilot på serversidan. Du kan även begränsa max kurvförändring per skrivning (t.ex. `±1 K`).
- **Backup vid Skarp drift:** Första gången du slår på *Skarp drift* sparas pumpens kurva, offset, varmvattenläge och värmespärr. Paus, simulering, omstart och **Återställ pumpens ursprung** skriver tillbaka de värdena. Saknas en backup återställs grundkurva, normalt varmvatten (`47041`), period `20` och värme PÅ (`47371`).
- **Watchdog för frysta givare & `-3276.8`-filter:** Avvisar automatiskt Nibes felvärde `-3276.8` och orimliga temperaturer; har en innegivare inte uppdaterats på över 2,5 timmar nollställs inomhuskompenseringen säkert till `0.0`.
- **Larmövervakning (`45001`):** Vid aktivt Nibe-larm visas en röd larmbanner högst upp över alla flikar och automatiska kurv-/GM-skrivningar pausas automatiskt.
- **Elprismodeller, Elnätstariff & Effektvakt:** Välj mellan *Smart Trading*, *Egna fasta prisgränser (`kr/kWh`)* eller *Kombinerad (Hybrid)*, lägg in direkt Tibber API-token, höglasttariff samt valfri Effektvakt (Tibber Pulse / P1).
- **✨ Rådgivare & Besparing:** Analyserar verkliga kompressorcykler (värme vs varmvatten), värmedrifts-ΔT, GP1 viloläge utifrån husets våningsantal, Nibes riktkurvor utifrån energiklass och en interaktiv *"Vad kostar 1 grad?"*-skala.

### Simuleringsläge vs Skarp drift
- **Simuleringsläge (standard):** Läser alla riktiga givare, elpriser och väderprognoser men skriver **inget** till värmepumpen. Perfekt för att verifiera beräkningar och beslutslogg första dygnet.
- **Skarp drift:** Skriver beräknade värden till Home Assistant (med inbyggt State-Diff-skydd så identiska värden aldrig skrivs i onödan).
- **OBS om du kör NibePi samtidigt:** Pausa eller stäng av motsvarande reglering i NibePi innan du slår på *Skarp drift* i NibePilot, så inte två system skriver till samma Nibe-register samtidigt.

---

## English

Connect the pump with Home Assistant's own [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) integration (local **NibeGW** or **Modbus**) or [myUplink](https://www.home-assistant.io/integrations/myuplink/). A NibeGW is easiest to build with [ESPHome](https://github.com/elupus/esphome-nibe). Writing through myUplink needs Premium (*Change settings*).

The Swedish tables above are the NibeGW entity checklist (diagnostics to read, configuration to write). In NibePilot choose the same connection, click **Auto-discover**, and stay in **Simulation** until the log looks right. The first switch to **Active control** saves the pump's current settings and restores them when you pause or stop.
