# NibePilot – Dokumentation / Documentation

Hur pumpen kopplas in: [NibeGW och Modbus](https://www.home-assistant.io/integrations/nibe_heatpump/) (gateway: [ESPHome NibeGW](https://github.com/elupus/esphome-nibe)) eller [myUplink](https://www.home-assistant.io/integrations/myuplink/). Manual för entiteter och husets givare: [docs/manual.md](https://github.com/fpow1/nibepilot/blob/main/docs/manual.md). Kort anslutningsöversikt: [docs/anslutning.md](https://github.com/fpow1/nibepilot/blob/main/docs/anslutning.md). Modellmatris & registerkällor: [docs/modellmatris.md](https://github.com/fpow1/nibepilot/blob/main/docs/modellmatris.md). Moduler och formler: [docs/moduler.md](https://github.com/fpow1/nibepilot/blob/main/docs/moduler.md).

## Svenska

### Kom igång på 2 minuter
1. **Anslut värmepumpen i Home Assistant:**
   - **NibeGW / Modbus (lokalt):** lägg till [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) och aktivera entiteterna i tabellen nedan. NibeGW byggs enklast med [ESPHome](https://github.com/elupus/esphome-nibe).
   - **myUplink (moln / distans):** lägg till [myUplink](https://www.home-assistant.io/integrations/myuplink/). Skrivning kräver Premium (*Ändra inställningar*).
2. **Installera & Starta** tillägget och slå på **Visa i sidopanelen**.
3. Öppna **NibePilot** i Home Assistants sidomeny.
4. Öppna **NibePilot** i Home Assistants sidomeny.
5. Gå till **System & Entiteter** (eller följ **Startguiden**), välj **Nibe-modell** (22 konkreta modeller i F- och S-serien + Anpassad – anpassar pumptyp, kompressortyp och F/S-register automatiskt), **Anslutning** (*NibeGW / MODBUS40*, *Modbus TCP*, *myUplink* eller *Auto*), antal klimatsystem (`1–4`), antal borrhål samt ditt elområde (`SE1–SE4`, `NO1`, `DK1`, `FI`), och klicka **Sök & fyll i Nibe-entiteter automatiskt** + **Spara ändringar**.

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

> **Tips:** Efter att du aktiverat entiteterna tar det ca 30 sekunder för Home Assistant att ladda om Nibe-integrationen och läsa in värdena. Gå sedan till **NibePilot → System & Entiteter**, välj din Nibe-modell och klicka **Sök & fyll i Nibe-entiteter automatiskt** + **Spara ändringar** (hämtar färsk entitetslista och byter automatiskt ut gamla pumpentiteter vid t.ex. byte från myUplink till Modbus, utan att röra husets givare).
>
> **S-serien (Modbus TCP & myUplink):** Pumpar i S-serien (`S1155`, `S1156`, `S1255`, `S1256`, `S735`, `S2125`, `F2050 + VVM S320/S325/S500`, `SMO S40`) använder andra Modbus-register än F-serien (`30001` BT1, `30005` BT2, `30007` BT3, `30008`/`30009` BT7/BT6, `30010`/`30011` BT10/BT11, `31029` prio, `31976`/`1975` larm, `40026` kurva, `40030` offset, `40056` VV-behov, `40697` extra VV, `30020`/`30021` på S735 samt modellberoende gradminuter `40012`/`40018`/`40940` verifierade mot `DM`; se `docs/modellmatris.md`). Välj rätt S-modell och anslutning i NibePilot först så kolliderar inga register. Via **myUplink** väljer NibePilot `binary_sensor.*_alarm` före `sensor.*_alarm_number`, godkänner S1256 `sensor.degree_minutes_40012` (`DM`), väljer `calculated_supply_climate_system_1` framför `maximum_allowable_calculated_supply`, och spärrar givarkalibreringar (som `BT12`), `EB101-BT28`, `BT63` samt `40159`-switchar/`Hz` på `dm_start_heating` (dold som standard på inverter).

### Inbyggda säkerhetsskydd
- **Central säkerhetsmotor, fail-closed skrivmål & klimatsystemsskydd (`S1`–`S4`):** Alla skrivningar passerar centrala `SafetyValidator` (`validate_write_target()`, obligatorisk skrivkontext för Nibe-register, `300 s`-cache och single-writer-skydd). Overifierade skrivmål (t.ex. okända `number.*` i fliken *Alla*), okänd pumpserie på lokala profiler (`custom` + `auto`) samt förväxlade eller tvetydiga klimatsystem (`S1`–`S4` vid `climate_systems > 1` eller saknad kontext) blockeras på serversidan med `0` HA-skrivningar.
- **Backup vid Skarp drift:** Första gången du slår på *Skarp drift* sparas pumpens kurva, offset, varmvattenläge och värmespärr. Paus, simulering, omstart och **Återställ pumpens ursprung** passerar `SafetyValidator`, aktiverar aldrig Skarp drift automatiskt, och skriver tillbaka de värdena. Misslyckas ett värde fortsätter resten, och loggen visar vad som inte kom tillbaka. Saknas en backup återställs grundkurva, normalt varmvatten (`47041`), period `20` och värme PÅ (`47371`).
- **Watchdog för frysta givare, `°C`-spärrskydd & `-3276.8`-filter:** Avvisar automatiskt Nibes felvärde `-3276.8` och orimliga temperaturer; har en innegivare inte uppdaterats på över 2,5 timmar nollställs inomhuskompenseringen säkert till `0.0`. Fälten för Nibes rumsgivarspärr (`47394`/`47402`) ligger under *Pumpar, Kompressor & Drift* och ignorerar `°C`-termometrar med tydlig notis om någon råkar mappa fel.
- **Tidsstyrt Bortaläge med smart förvärmning:** Ange planerad hemkomsttid (`datum + tid`) så värmer NibePilot upp huset (`2–36 h` ledtid utifrån golvvärme/`combo`/radiatorer, tröghet, temperatursänkning & utetemp, med Elpatronvakt) samt varmvattnet (`~3 h` före) och avslutar Bortaläget automatiskt vid ankomst (inklusive kopplad HA-entitet).
- **Larmövervakning & säker kvittering:** Vid aktivt Nibe-larm (`45001`, S-seriens `31976`/`1975` eller myUplink `binary_sensor.*_alarm`) visas en larmbanner över alla flikar och skrivningarna pausas. Svarar en kopplad larmgivare `unknown` eller `unavailable` pausas de också. En aktiv numerisk larmkod kan kvitteras direkt i bannern för pågående händelse (och återaktiveras under *Diagnostik*); kvitteringen nollställs automatiskt när givaren återgår till OK, andra/nya koder stoppar alltid driften och binära larmgivare (`binary_sensor`) kan inte kvitteras. I Skarp drift styr ett avbrott i elpris eller väder inte pumpen på en påhittad kurva – påslaget blir `0` när cachen har gått ut.
- **Elprismodeller, Elnätstariff & Dubbla elmätare:** Välj mellan *Smart Trading*, *Egna fasta prisgränser (`kr/kWh`)* eller *Kombinerad (Hybrid)*, lägg in direkt Tibber API-token, höglasttariff samt både **Effektmätare hus** (Tibber Pulse / P1) och **Elmätare värmepump** (t.ex. Shelly 3EM eller S-seriens EM — med stöd för separata mätare för innedel + utedel på luft/vatten) för anti-ping-pong vid solöverskott, uppdelning i effektvakt och mätt pump-kWh/kostnad.
- **Långtidshistorik & CSV-export:** Flerårig dygnsdatabas (`daily_summary` i SQLite WAL) för utetemp, borrhål 1 & 2, ΔT, drifttimmar, driftviktat elpris samt mätt `pump_kwh` och `pump_cost_sek` – med trendgrafer (30d/90d/1 år/Alla) och Excel-vänlig CSV-export under *Diagnostik & Logg*.
- **✨ Rådgivare & Besparing:** Analyserar verkliga kompressorcykler (värme vs varmvatten), värmedrifts-ΔT (skilt från realtidens ögonblicksvärde), GP1 viloläge utifrån husets våningsantal, Nibes riktkurvor utifrån energiklass, uppskattad dygns-/månadskostnad med separat elmätartäckning (≥ 18 h mätning / 6–18 h skalad), prisjämförelse mot periodsnitt och en interaktiv *"Vad kostar 1 grad?"*-skala.

### Simuleringsläge vs Skarp drift
- **Simuleringsläge (standard):** Läser alla riktiga givare, elpriser och väderprognoser men skriver **inget** till värmepumpen. Perfekt för att verifiera beräkningar och beslutslogg första dygnet.
- **Skarp drift:** Skriver beräknade värden till Home Assistant (med inbyggt State-Diff-skydd så identiska värden aldrig skrivs i onödan, fail-closed `300 s`-entitetscache med `min`/`max`/`step`-begränsning, överhoppning av både `unavailable`- och `unknown`-entiteter, strikt config-validering/`config.corrupt.*.json`-backup samt isolerad backoff med tydlig HA-feltext i loggen om en enskild skrivning misslyckas; omätta gradminuter från skrivbara `number.*`-register märks `~... GM` och undantas från automatiska GM-skydd och historik/grafer).
- **OBS om du kör NibePi samtidigt:** Pausa eller stäng av motsvarande reglering i NibePi innan du slår på *Skarp drift* i NibePilot, så inte två system skriver till samma Nibe-register samtidigt.

---

## English

Connect the pump with Home Assistant's own [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) integration (local **NibeGW** or **Modbus**) or [myUplink](https://www.home-assistant.io/integrations/myuplink/). A NibeGW is easiest to build with [ESPHome](https://github.com/elupus/esphome-nibe). Writing through myUplink needs Premium (*Change settings*).

The Swedish tables above are the NibeGW entity checklist (diagnostics to read, configuration to write). In NibePilot choose your **Nibe model** (22 concrete models across F- and S-series plus Custom, which adapts pump type, compressor type, and register maps automatically) and your separate connection profile (**NibeGW / MODBUS40**, **Modbus TCP**, or **myUplink** — see `docs/modellmatris.md`), click **Auto-discover** (which refreshes the HA entity list and replaces pump mappings when switching connections while keeping home sensors intact), and stay in **Simulation** until the log looks right. Unverified write targets, unknown local pump series (`custom` + `auto`), and mismatched or ambiguous climate-system targets (`S1`–`S4` when `climate_systems > 1` or missing context) are blocked fail-closed server-side with zero HA writes, and all Nibe register writes require an explicit safety write context (with `away_mode_entity` handled separately). The HTTP server enforces pre-body authentication (except `GET /api/health`), bounded chunked trailers, request timeouts, `relative_to()` static path checks, strict JSON booleans (`HTTP 400`), and generic `500` error responses. You can connect both a **House power meter** (Tibber Pulse / P1) and dedicated **Heat pump power meters** (Shelly 3EM / S-series EM, including separate indoor + outdoor meters for air/water heat pumps with fail-closed outage protection) for solar surplus anti-ping-pong, peak shaving breakdown, and measured `pump_kwh`/coverage-aware cost comparisons (`>= 18 h` measured / `6–18 h` scaled, plus pump price vs period average and capped potential) in multi-year daily SQLite history, CSV exports, and the Advisor. The 36h electricity price and weather charts show a live `"Now HH:MM"` marker with past-time shading across both 15-min and 60-min price slots. Away mode supports a planned return date/time with smart pre-heating (`floor`/`combo`/`radiators`, thermal mass & outdoor temperature, Heater Guard active) and automatic end at arrival (including linked HA away entities). The first switch to **Active control** saves the pump's current settings and restores them via `SafetyValidator` when you pause or stop (never re-enabling Active control automatically). Numeric writes use a fail-closed `300 s` entity cache to clamp to each entity's `min`/`max` and snap to `step`, both `unavailable` and `unknown` entities are skipped, invalid config updates return `HTTP 400` while corrupt `config.json` files are backed up as `config.corrupt.*.json` with valid fields preserved, and failing writes use isolated per-entity exponential backoff while logging HA's error details (if an add-on update doesn't show immediately in HA, click **Add-on Store → ⋮ → Check for updates**). Unmeasured degree minutes read from a writable `number.*` entity are marked `~... GM` in the UI, excluded from automatic GM protections and history, and missing values leave gaps in history/indoor charts instead of plotting `0`. For VV-AI, unlearned weekdays follow the electricity price level when price steering is enabled (otherwise Normal), keeping the comfort temperature floor guard active. An active alarm, or an alarm sensor that is `unknown` or `unavailable`, pauses writes; specific active numeric alarm codes can be acknowledged for the ongoing event (auto-cleared on OK; new codes still block, binary alarms cannot be acknowledged). A price or weather outage in Active control does not steer the pump on a made-up curve.
