# NibePilot – Dokumentation / Documentation

Fullständig manual: [docs/manual.md](https://github.com/fpow1/nibepilot/blob/main/docs/manual.md) · Anslutning: [docs/anslutning.md](https://github.com/fpow1/nibepilot/blob/main/docs/anslutning.md) · Modeller och register: [docs/modellmatris.md](https://github.com/fpow1/nibepilot/blob/main/docs/modellmatris.md) · Felrapporter: [GitHub Issues](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml)

## Svenska

> **Beta under utveckling.** Byggd för och testad på en F1245 (bergvärme). Andra modeller bygger på användarnas återkoppling.

### Vad kan styras?

| Anslutning | NibePilot kan |
| :--- | :--- |
| **NibeGW / MODBUS 40** (F-serien) | Övervaka och styra kurvjustering och varmvattenläge |
| **Modbus TCP** (S-serien) | Övervaka. Kurvjustering S1 (40031) som beta du själv slår på |
| **myUplink** | Övervaka. Kurvjustering S1 som beta du själv slår på (av från början) |

*Simulering fungerar för alla anslutningar utan beta. För att styra: NibeGW behöver ingen beta, Modbus TCP behöver S-betan och myUplink behöver myUplink-betan, och sedan Skarp drift.*

Automatiken ändrar aldrig kurvlutning, stopptemperaturer, min/max framledning eller gradminuter. Värden utanför gränserna avvisas, varje ändring är högst 1 K och kontrolleras mot pumpen efteråt. Kurvlutning, stopptemperaturer och min/max framledning kan du ändra själv under *Värmekurva & Läge* (F-serien via NibeGW, Skarp drift), med bekräftelse och logg. Gradminuter skrivs aldrig.

### Kom igång

1. Koppla in pumpen i Home Assistant med [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) (NibeGW byggs enklast med [ESPHome](https://github.com/elupus/esphome-nibe)) eller [myUplink](https://www.home-assistant.io/integrations/myuplink/).
2. Slå på entiteterna i tabellen nedan. Många är avstängda från början, under **entiteter som inte visas**.
3. Starta tillägget, slå på **Visa i sidopanelen** och öppna NibePilot.
4. Följ startguiden: välj pumpmodell, anslutning och elområde och klicka **Sök och fyll i automatiskt**.
5. Låt den gå i **Simulering** och läs beslutsloggen. Slå på **Skarp drift** när det ser rätt ut.

### Entiteter för NibeGW (F-serien)

**Inställningar → Enheter och tjänster → Nibe Heat Pump → din pump.** NibePilot läser alla och skriver bara till dem som är markerade *Skriver*.

| Namn i Home Assistant | `entity_id` | Används till | |
| :--- | :--- | :--- | :--- |
| `BT1 Outdoor Temperature` | `sensor.bt1_outdoor_temperature_40004` | Utetemperatur (inte `BT1 Average`) | Läser |
| `BT2 Supply temp S1` | `sensor.bt2_supply_temp_s1_40008` | Framledning S1 | Läser |
| `EB100-EP14-BT3 Return temp` | `sensor.eb100_ep14_bt3_return_temp_40012` | Returledning | Läser |
| `Calc. Supply S1` | `sensor.calc_supply_s1_43009` | Beräknad framledning S1 | Läser |
| `EB100-EP14-BT10 Brine In Temp` | `sensor.eb100_ep14_bt10_brine_in_temp_40015` | Köldbärare in (bergvärme) | Läser |
| `EB100-EP14-BT11 Brine Out Temp` | `sensor.eb100_ep14_bt11_brine_out_temp_40016` | Köldbärare ut (bergvärme) | Läser |
| `BT7 HW Top` | `sensor.bt7_hw_top_40013` | Varmvatten topp | Läser |
| `BT6 HW Load` | `sensor.bt6_hw_load_40014` | Varmvatten laddning | Läser |
| `Degree Minutes (16 bit)` | `sensor.degree_minutes_16_bit_43005` | Gradminuter | Läser |
| `Compressor State EP14` | `sensor.compressor_state_ep14_43427` | Kompressor på/av | Läser |
| `Supply Pump Speed EP14` | `sensor.supply_pump_speed_ep14_43437` | GP1 värmebärarpump | Läser |
| `EP14-GP2 Brine Pump Status EP14` | `sensor.ep14_gp2_brine_pump_status_ep14_43439` | GP2 köldbärarpump | Läser |
| `Int. el.add. Power` | `sensor.int_el_add_power_43084` | Elpatron (kW) | Läser |
| `Prio` | `sensor.prio_43086` | Värme eller varmvatten | Läser |
| `Alarm` | `sensor.alarm_45001` | Larm, pausar all styrning | Läser |
| `Heat Curve S1` | `number.heat_curve_s1_47007` | Värmekurva S1. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Heat Offset S1` | `number.heat_offset_s1_47011` | **Kurvjustering S1, huvudstyrningen** | **Skriver** |
| `Hot water comfort mode` | `select.hot_water_comfort_mode_47041` | Varmvattenläge Ekonomi/Normal/Lyx | **Skriver** |
| `Temporary Lux` | `select.temporary_lux_48132` | Knappen *Starta extra varmvatten* | **Skriver** |
| `Period HW` | `number.period_hw_47134` | Paus i varmvattnet vid högt elpris | **Skriver** |
| `Allow Heating` | `switch.allow_heating_47371` | Sommarläge | **Skriver** |
| `Stop Temperature Heating` | `number.stop_temperature_heating_47375` | Visas. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Stop Temperature Additive` | `number.stop_temperature_additive_47376` | Visas. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Min Supply System 1` | `number.min_supply_system_1_47015` | Min framledning S1. Visas. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Max Supply System 1` | `number.max_supply_system_1_47019` | Max framledning S1. Visas. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `DM start heating` (valfri) | `number.dm_start_heating_47206` | Rådgivaren | Läser |

Beroende på pump: inverter `Compressor Frequency, Actual` (`43136`), frånluft/FLM `BT20`/`BT21` (`40025`/`40026`), luft/vatten `EB100-BT16` (`40020`), fler klimatsystem framledning och kurvjustering för S2–S4. För S-serien och myUplink, se [manualen](https://github.com/fpow1/nibepilot/blob/main/docs/manual.md).

### Säkerhet i korthet

- **Simulering som standard.** Inget skrivs förrän du slår på Skarp drift.
- **Backup.** Första gången du slår på Skarp drift sparas pumpens värden. Paus, simulering och *Återställ pumpens ursprung* lägger tillbaka dem.
- **Larm pausar.** Ett aktivt larm, eller en larmgivare som inte svarar, stoppar all styrning.
- **Inga påhittade värden.** Saknas elpris eller väder i Skarp drift blir justeringen 0. Saknad mätning visas som lucka, aldrig som 0.
- **Ett system i taget.** Kör du NibePi, stäng av dess reglering innan Skarp drift. Etiketten högst upp visar vem som styr, och ändras kurvjusteringen utanför NibePilot pausar den där i 6 timmar.
- **Kontroll och tak.** Varje skrivning jämförs med pumpens värde efteråt. Tar pumpen inte värdet pausas skrivningar dit i 30 minuter. Högst 48 skrivningar per entitet och 16 K kurvändring per dygn.
- **Vakthund.** Är det mer än 1,5 °C kallare inne än målet sänks kurvan aldrig för att spara pengar.
- **Diagnostik.** *Ladda ner diagnostik* under *Diagnostik och logg* ger en fil att bifoga på GitHub, utan token och exakt position.

---

## English

> **Beta, under development.** Built for and tested on an F1245 (ground source). Other models rely on users' feedback.

| Connection | NibePilot can |
| :--- | :--- |
| **NibeGW / MODBUS 40** (F-series) | Monitor and control curve offset and hot water mode |
| **Modbus TCP** (S-series) | Monitor. Curve offset S1 (40031) as an opt-in beta |
| **myUplink** | Monitor. Curve offset S1 as an opt-in beta (off by default) |

The automation never changes curve slope, stop temperatures, min/max supply or degree minutes. Out-of-range values are rejected, every change is at most 1 K and is verified against the pump afterwards. You can change curve slope, stop temperatures and min/max supply yourself under *Heating curve & mode* (F-series via NibeGW, Active control), with a confirmation and a log entry. Degree minutes are never written. If the buttons are grey with "No entity mapped yet", enable the entity in Home Assistant (e.g. `Min Supply System 1`/`Max Supply System 1`), press Auto-fill under *System & entities* and Save.

**Get started:** connect the pump in Home Assistant with [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) or [myUplink](https://www.home-assistant.io/integrations/myuplink/), enable the entities in the table above (the *Skriver* rows are the only ones NibePilot writes: curve offset S1, hot water mode, temporary lux, HW period and allow heating), start the add-on, open it from the sidebar and follow the wizard. Stay in **Simulation** and read the decision log before switching on **Active control**.

**Safety:** simulation by default; pump settings are backed up the first time you go active and restored on pause or simulation; an active or unresponsive alarm stops all control; no made-up prices or weather in active control; run only one controlling system at a time (switch off NibePi's regulation first); a badge shows who controls and changes made outside NibePilot pause it for 6 hours; every write is verified, with daily caps; a house watchdog never lowers the curve on a cold house; *Download diagnostics* gives a file for bug reports without token or exact position.

**Bugs:** [GitHub Issues](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml) with pump model, connection, version and the log from *Diagnostics & log*.
