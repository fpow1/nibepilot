# Modellmatris, Anslutningsprofiler & Registeröversikt — NibePilot

> **Gäller från 1.9.22 och går före äldre uppgifter nedan.** Vilken anslutning som rekommenderas och vilka modeller som är bekräftade på riktig pump: [manualen](manual.md#vilka-pumpar-är-kartlagda-och-på-vilken-dokumentation).
>
> | Pump och anslutning | Övervakning och historik | Automatisk styrning |
> | --- | --- | --- |
> | F-serien via NibeGW / MODBUS40 | Ja | Ja: kurvjustering, varmvattenläge, tillfällig lyx, VV-period, fläktsteg |
> | F-serien via myUplink | Ja | Bara med myUplink-betan: kurvjustering S1 |
> | S-serien via Modbus TCP | Ja | Bara med S-betan: kurvjustering S1 (`40031`) |
> | S-serien via myUplink | Ja | Bara med myUplink-betan: kurvjustering S1 |
>
> NibePilot skriver aldrig kurvlutning, stopptemperaturer, min/max framledning eller gradminuter.
> S-seriens register enligt yozik04/nibe (samma filer som Home Assistant använder): `30002` BT1, `30006` BT2, `30008` BT3, `30009`/`30010` BT7/BT6, `30011`/`30012` BT10/BT11, `31976` larm, `40012` gradminuter, `40027` kurva S1, `40031` offset S1, `40057` VV-behov, `40698` mer varmvatten (`40226` är bara antal minuter), `40105` ventilationsläge, `31018` beräknad framledning, `31047` kompressorfrekvens, `31028` tillsatseffekt, `31103`/`31105` GP1/GP2 (`31637` för GP1 på VVM S320/S325/S2125; på SMO S40 är `31637` i stället `EB101-GP12`), `31820` avfrostning, `32196` klass 1-larm, BT16 `31623` (EB101 utedel) eller `31625`/`31627` (S735). `30363` är S135 (frånluftsmodul) och används inte som BT16.
>
> **Kartläggningsrevision 1.9.22 (yozik04/nibe 2.27.0, alla modellfiler):** Tillåt värme mappas bara mot `47371`, aldrig `47137` *Driftläge* (Auto/Manuellt/Endast tillsats). `47371` verkar enligt registerlistan bara i driftläge Manuellt. Solcells-/EME 20-register (`42035`, `32177`, `32179`) och pumpens egna prisregister (`41427`, `411xx`, `46xxx`) används aldrig som husets effekt eller elpris. På F-serien VVM/SMO 40 är BT16 `44363` (EB101-EP14 utedel), inte `40949` (F135). `30005` är EP21-BT2, `40026`/`40030` hör till klimatsystem 2, `40056` är extern justering med rumsgivare och `40940` är GP12 över Modbus TCP (men gradminuter i myUplink).


Den här översikten täcker samtliga **22 konkreta pumpmodeller** (plus `custom`, totalt **23 poster**) i [pump_models.py](../nibepilot/backend/pump_models.py) och hur mappning, UI, servervalidering ([entity_specs.py](../nibepilot/backend/entity_specs.py), [safety_validator.py](../nibepilot/backend/engine/safety_validator.py)) och styrlogik skiljer mellan **transport/integration** och **registerschema**.

> **Grundprincip:** NibePilot antar aldrig att ett registernummer eller en engelsk textsträng betyder samma sak på alla modeller. Där källor saknas eller skiljer sig mellan firmware/integrationer markeras läsentiteter som *Overifierade* i UI, medan **alla overifierade eller semantiskt felaktiga skrivmål blockeras fail-closed** på serversidan av `SafetyValidator` innan någon HA-skrivning sker.

---

## 1. Källhänvisningar & dokumentdatum (kontrollerade 2026-12-09)

NibePilot skiljer mellan officiellt dokumenterade uppgifter, observationer från riktiga Home Assistant-installationer och overifierade modellvarianter:

| Källa | Typ & version / datum | Länk & vad som styrks |
| :--- | :--- | :--- |
| **Home Assistant `nibe_heatpump`** | Officiell HA-integration (bygger på `yozik04/nibe`, kontrollerad 2026-12-09) | [home-assistant.io/integrations/nibe_heatpump](https://www.home-assistant.io/integrations/nibe_heatpump/) & [github.com/yozik04/nibe](https://github.com/yozik04/nibe) — Stöder F-serie via NibeGW (UDP port `9999`/`10000`) och S-serie via inbyggd `Modbus TCP/IP` (port `502`) eller seriell Modbus |
| **ESPHome NibeGW** | Open-source-implementation (kontrollerad 2026-12-09) | [github.com/elupus/esphome-nibe](https://github.com/elupus/esphome-nibe) — Emulerar NIBE MODBUS 40 på F-seriens RS-485-buss via UDP |
| **Home Assistant `myuplink`** | Officiell HA-integration (kontrollerad 2026-12-09) | [home-assistant.io/integrations/myuplink](https://www.home-assistant.io/integrations/myuplink/) — Molnbaserade entiteter i klartext (och ibland med inbäddat parameter-ID, särskilt på S-serie) |
| **NIBE Installatörsmanual MODBUS 40** | Officiell NIBE-dokumentation (F-serie RS-485 RTU, `9600 8N1`, Meny `5.2`, kontrollerad 2026-12-09) | `ModbusManager` / `LOG.SET`, Modbus RTU FC03/FC16; dokumenterade exempelsensorer `40004` (BT1), `40008` (BT2), `40012` (BT3), `40013` (BT7), `40014` (BT6), `40015` (BT10), `40016` (BT11), `43005` (DM) |
| **NIBE M12676 — Modbus TCP/IP för S-serie** | Officiell NIBE-handbok (*Modbus TCP/IP for S-series*, Meny `7.5.9`, firmware `>= 2.2.1`, kontrollerad 2026-12-09; TIF EN 2512 kontrollerad 2026-12-11) | Port `502`, FC04 (input registers `3xxxx`), FC03/FC06/FC16 (holding/coils `4xxxx` m.fl.), max 20 register/fråga, max 100 reg/s, lokal IP-åtkomstlista samt *"Export all registers"* till USB för exakt modelltabell. TIF EN 2512 bekräftar även energiregistren `1575`–`1585` (levererad värme, u32, /10 kWh, FC04), `2166` "Instantaneous used power" (u32, /10 W, FC04) samt `1083` (kompressorstarter) och `1087` (drifttimmar, s32, h) — live-närvaro per modell/firmware varierar (2166 saknas t.ex. i vissa exporter) och är overifierad i NibePilot; COP och kompressorsteg/drifttid planeras i 1.9.14 efter testarbekräftelse på riktig hårdvara |
| **Användarobservationer (NibePilot-användare i HA)** | Rapporterade skärmbilder & HA-entitetslistor (december 2026) | Verkliga entitetsexempel för **S1256** (`sensor.degree_minutes_40012` i `DM`, `sensor.compressor_frequency_current_31047_2` i `Hz`, `binary_sensor.*_alarm`, `calculated_supply_climate_system_1`, samt kollisionen `40159` -> `switch.step_controlled_additional_heat_accessory`) och **VVM S325** (`number.*` skrivbara DM utan separat sensor samt saknade `curve_offset_s1`/`heat_curve_write_s1` i myUplink) |

---

## 2. Översikt per modellfamilj (alla 22 konkreta modeller + `custom`)

| Familj / Grupp | Modeller i `pump_models.py` | Registerschema (`series`) | Typ | Kompressor | Inbyggd VVB | RMU-40 (virtuell) | Fläkt / Ventilation |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Bergvärme F-serie (On/Off)** | `f1245`, `f1145`, `f1345` *(dubbelkompressor)* | `f_series` | `ground` | `on_off` | `f1245`: Ja<br>`f1145`/`f1345`: Nej | Ja *(endast `nibegw`)* | Endast med `has_flm` |
| **Bergvärme F-serie (Inverter)** | `f1255`, `f1155`, `f1355` *(dubbelkompressor)* | `f_series` | `ground` | `inverter` | `f1255`: Ja<br>`f1155`/`f1355`: Nej | Ja *(endast `nibegw`)* | Endast med `has_flm` |
| **Bergvärme S-serie (Inverter)** | `s1255`, `s1155`, `s1256`, `s1156` | `s_series` | `ground` | `inverter` | `s1255`/`s1256`: Ja<br>`s1155`/`s1156`: Nej | **Nej** *(dold + spärrad)* | Endast med `has_flm` |
| **Frånluft F-serie (On/Off)** | `f370`, `f470` | `f_series` | `exhaust` | `on_off` | Ja | Ja *(endast `nibegw`)* | Ja *(ej `low_cpr_enabled`)* |
| **Frånluft F-serie (Inverter)** | `f730`, `f750` | `f_series` | `exhaust` | `inverter` | Ja | Ja *(endast `nibegw`)* | Ja *(inkl. `low_cpr_enabled`)* |
| **Frånluft S-serie (Inverter)** | `s735` | `s_series` | `exhaust` | `inverter` | Ja | **Nej** *(dold + spärrad)* | Ja *(inkl. `low_cpr_enabled`)* |
| **Luft/Vatten F-serie (Inverter)** | `f2040_vvm`, `f2050_vvm`, `f2120_vvm`, `f_smo` *(SMO 20/40)* | `f_series` | `air_water` | `inverter` | VVM: Ja<br>`f_smo`: Nej | Ja *(endast `nibegw`)* | **Nej** *(dold + spärrad)* |
| **Luft/Vatten S-serie (Inverter)** | `f2050_vvm_s`, `s2125_vvm_s`, `smo_s40` *(SMO S40)* | `s_series` | `air_water` | `inverter` | VVM S: Ja<br>`smo_s40`: Nej | **Nej** *(dold + spärrad)* | **Nej** *(dold + spärrad)* |
| **Anpassad** | `custom` | `auto` *(måste väljas explicit för `nibegw`/`modbus_tcp`)* | valbar | valbar | valbar | Endast om explicit `f_series` + `nibegw` | Valbar (`exhaust` / `has_flm`) |

---

## 3. Transport / integration vs Registerschema (`nibegw`, `modbus_tcp`, `myuplink`)

NibePilot skiljer på **integrationstyp** (`pump_profile.connection_type`) och **modellens registerschema** (`pump_series` / `effective_series`). `resolve_mapping_profile()` i [entity_specs.py](../nibepilot/backend/entity_specs.py) väljer exakt **en** profil och blandar aldrig profiler:

- **RCU / MODBUS 40 (F-serie RS-485):** F-seriens `MODBUS 40` / `RCU` via RS-485 delar samma F-serieregisterschema som `NibeGW` (`nibegw`), **inte** S-seriens inbyggda `Modbus TCP/IP`. I NibePilot används därför profilen `nibegw` för `NibeGW / MODBUS 40 / RCU (F-serie, lokal)`.
- **Modbus TCP/IP (S-serie, lokal):** S-seriens inbyggda nätverks-Modbus (`Menu 7.5.9`, port `502` enligt NIBE `M12676`, exponerad via HA `nibe_heatpump`). Profilen `modbus_tcp` tillåter **endast** `s_series`.
- **myUplink (moln-API):** Stöder både `f_series` och `s_series` via HA `myuplink`. Entiteter namnges i klartext, men på S-serien (observerat bl.a. på S1256) kan HA-entitetsnamn innehålla ett femsiffrigt parameter-/register-ID som suffix (t.ex. `sensor.degree_minutes_40012`). NibePilot kontrollerar därför semantik, enhet (`DM`, `°C`, `Hz`), `device_class`, skrivbehörighet och pumpserie istället för att blint förkasta alla siffror.
- **Okänd serie (`custom` + `pump_series = "auto"`) med `nibegw` eller `modbus_tcp`:** Dessa enserieprofiler kräver en känd eller entydigt härledd serie. Om serien är `auto` returnerar `resolve_mapping_profile()` **`verified = False` (`reason = "unknown_pump_series"`)**, RMU-40 spärras, och alla fysiska HA-skrivningar blockeras fail-closed av `SafetyValidator`.

| Område | `nibegw` — NibeGW / MODBUS 40 / RCU (F-serie, lokal) | `modbus_tcp` — Modbus TCP/IP (S-serie, lokal) | `myuplink` — myUplink (F- & S-serie, moln) | Okänd serie / Seriekonflikt |
| :--- | :--- | :--- | :--- | :--- |
| **Giltiga registerscheman** | Endast `f_series` (explicit eller härledd) | Endast `s_series` (explicit eller härledd) | `f_series` och `s_series` *(tillåts även med `auto`)* | **Spärrad** (`verified = False`, `reason = "unknown_pump_series"` / `"series_connection_mismatch"`) |
| **Tillåtna adresser & namn** | Endast F-seriens MODBUS 40-register (`40004`–`48132`, `10060`–`10360`) | Endast S-seriens Modbus TCP-register (`30002`–`31976`, `40027`/`40031`/`40057`/`40698`, gradminuter `40012`) | Parameternamn i klartext (blotta `nibe_30001`-adresser & NibeGW-namn avvisas; S-serie-ID med verifierad semantik+enhet godkänns) | Alla skrivmål blockeras fail-closed; auto-discovery körs ej |
| **Skrivintervall & krav** | Lokal direkt skrivning av kurvjustering och varmvattenläge (konfigurerbar `min_write_interval_min`, max 1 K per skrivning) | **Inga skrivningar** (bara övervakning tills registren är bekräftade) | **Inga skrivningar** (bara övervakning) | **0 HA-skrivningar** (spärrad i `SafetyValidator`, `apply_controls()` & API) |
| **Gradminuter (`degree_minutes`)** | `sensor.*_43005` (+ ev. skrivbar `number.*_43005`) | `40012` (enhet `DM`/`GM`). `40019` är "Begränsning GM" och `40940` är GP12, de godtas inte | `Degree minutes` / `current value` (`DM`) eller S-serie `sensor.degree_minutes_40012` (`DM`); skrivbar `number.*` märks som **omätt (`~... GM`)** | Ignoreras / markeras overifierad |
| **Larm (`alarm_number`)** | Numerisk `sensor.*_45001` (kvitteringsbar) | Numerisk `sensor.*` (`31976` / `1975` m.fl.) | `binary_sensor.*_alarm` eller numerisk `sensor.*` med larmsemantik (utan rena F-serieregister) | Fail-closed (`alarm_unknown = True`) om mappad |
| **Varmvattenstopp (`hotwater_period`)** | Stöds via skrivbar `47134` | **Stöds ej** (faller säkert tillbaka till **Ekonomi**) | **Stöds ej** (faller säkert tillbaka till **Ekonomi**) | **Stöds ej** |
| **Virtuell RMU-40** | Stöds via `10060`–`10360` eller NibeGW UDP (S1–S4) | **Inaktiverad** (S-serien använder RMU S40) | **Inaktiverad** | **Inaktiverad** |

---

## 4. Registeröversikt per källnivå

### A. Officiellt dokumenterade register (`NIBE MODBUS 40`, `M12676`, `yozik04/nibe`)
- **F-serie (`MODBUS 40` / `yozik04/nibe` `f_series`):**
  - *Mätning (MODBUS 40-manual + `yozik04/nibe`):* `40004` (BT1 utetemp), `40008` (BT2 framledning S1; på F750 prioriteras `40047` BT61 / `40048` BT62 efter växelventilen), `40012` (BT3 retur), `40013` (BT7 VV topp), `40014` (BT6 VV laddning), `40015`/`40016` (BT10/BT11 KB in/ut för bergvärme), `43005` (gradminuter `DM`).
  - *Övriga F-serieregister enligt `yozik04/nibe` modellkartor (kan skilja något mellan F-modeller):* `43009` (beräknad framledning S1), `40020` (BT16 förångare luft/vatten), `40025`/`40026` (BT20/BT21 frånluft/avluft), `43084` (tillsatseffekt), `43086` (prioritet), `43427` (kompressorstatus On/Off), `43136`/`41778` (kompressorfrekvens Hz Inverter), `43437`/`43439` (GP1/GP2; på F730/F750 är GP1 laddpumpen `43181` *Chargepump speed*, bekräftad på F750, eftersom `43437` där visar ~1 %), `45001` (larm), `47011`..`47008` (kurvjustering S1–S4), `47007`..`47004` (värmekurva S1–S4), `47015`/`47019` (min/max framledning S1), `47041` (VV-läge `select`), `48132` (Tillfällig Lyx), `47134` (VV periodtid), `47206` (`dm_start_heating` On/Off), `47260` (fläkthastighet), `47371` (Tillåt värme), `47375`/`47376` (värme-/tillsatsstopp), `47394`–`47391` & `47402`–`47399` (rumsgivarfaktor), `47049`/`47048`/`47047` (VV stopptemp), `10060`–`10360` (RMU-40 virtual room sensors).
- **S-serie (`M12676` + `yozik04/nibe` `s_series`):**
  - *Protokollregler (`M12676`, Menu `7.5.9`, FW `>= 2.2.1`):* Input-register (`3xxxx`, läses med FC04) är skrivskyddade mätvärden; styrparametrar ligger som holding/coils (`4xxxx` m.fl., FC03/FC06/FC16).
  - *Dokumenterade/kartlagda S-serieregister i `yozik04/nibe` (varierar med modell/firmware — kontrollera mot USB-export):* `30002` (BT1 utetemp), `30006` (BT2 framledning), `30008` (BT3 retur), `30009` (BT7 VV topp), `30010` (BT6 VV laddning), `30011`/`30012` (BT10/BT11 KB in/ut), `30020`/`30021` (BT20/BT21 S735), `31029` (prioritet), `40027` (värmekurva S1), `40031` (kurvjustering S1), `40057` (VV-läge / VV-behov), `40698` (Extra VV / More hot water).
  - *Energi & COP (M12676EN, TIF EN 2512 — officiellt dokumenterade, ej implementerade i NibePilot ännu):* `1575`–`1585` (levererad värme, u32, /10 kWh, FC04: `1577` värme komp+tillsats, `1585` värme enbart kompressor, `1575`/`1583` varmvatten, `1581` pool), `2166` (momentan använd effekt, u32, /10 W, FC04), `1083` (kompressorstarter, s32), `1087` (drifttimmar, s32, h). Live-exponering varierar per modell/firmware (2166 saknas t.ex. i vissa exporter; tillagt via firmware ~2.14.8 på S1255) — COP och kompressorsteg/drifttid planeras i 1.9.14 efter testarbekräftelse på riktig hårdvara. `1575`–`1585` är levererad (termisk) värme, aldrig elförbrukning.

### B. Observationer från riktiga Home Assistant-installationer (december 2026)
- **S1256 (HA `myuplink` / användarskärmbilder):**
  - `sensor.degree_minutes_40012` exponerar **32-bitars gradminuter (`DM`)** trots att `40012` är BT3 returtemperatur på F-serie.
  - `sensor.compressor_frequency_current_31047_2` exponerar aktuell kompressorfrekvens i **`Hz`**.
  - `binary_sensor.*_alarm` visar aktivt larm (`on`/`off`), medan numerisk `*_alarm_number` (`688` / `219`) ligger kvar med historisk larmkod.
  - `calculated_supply_climate_system_1` ska användas för beräknad framledning S1 — **inte** `maximum_allowable_calculated_supply` (`60 °C`).
  - Sökning efter `40159` matchade `switch.step_controlled_additional_heat_accessory` (inte `dm_start_heating`).
  - `number.stop_temperature_hw_high_temperature_40063` observerad på S1256-13 (Modbus TCP) som stopptemperatur för varmvatten i Lyx (`hw_stop_lux`).
- **VVM S325 (HA `myuplink`):**
  - `degree_minutes` exponerades enbart som skrivbar `number.*` (utan separat `sensor.*`) och markeras av NibePilot som **omätt (`~... GM`)** för skydd och historik.
  - Kurventiteter (`curve_offset_s1` / `heat_curve_write_s1`) saknades i vissa myUplink-uppsättningar beroende på användarplan/exponering.

### C. Overifierade / kollisionskänsliga register (skydd & säkra reservlägen)

| Entitetsnyckel / Register | Varför osäkert / modellberoende | Hur NibePilot skyddar sig (fail-closed) |
| :--- | :--- | :--- |
| **`40159`** (`dm_start_heating` S-serie) | Kolliderar med `switch.step_controlled_additional_heat_accessory` på S1256 och saknas på invertermodeller | Borttaget från auto-discover/tips; `switch.*` och `Hz` blockeras i UI, API (`400`) & runtime. Snabbstart faller säkert tillbaka på `indoor.dm_slow_target` (begränsat `<= -10.0`) och kräver uppmätt `DM` |
| **`40012`** (S1256 `DM` vs F-serie `BT3`) | `40012` = retur `BT3` (`°C`) på F-serie, `degree_minutes_40012` (`DM`) observerad på S1256 | `return_temp` kräver temp utan `degree.*minute`; `degree_minutes` kräver `DM`/`GM` och blockerar `°C`/BT3 även med `40012` i myUplink |
| **`40018`** (vissa S-kartor `DM` vs F-serie `BT14`) | `40018` = hetgas `BT14` (`°C`) på F-serie, `DM` i vissa S-seriedumpar | `degree_minutes` avvisar `°C`/`temperature`/`bt14`/`hot gas` och godkänner endast `DM`/`GM` |
| **`40026`** (S-serie `Heat Curve` klimatsystem 2 vs F-serie `BT21`) | `40026` = `BT21` (`sensor`, `°C`) på F-serie; på S-serie hör `40026` till klimatsystem 2 (värmekurva S1 är `40027`) | `heat_curve_write_s1` kräver `number.*` + kurvsemantik (ej `°C`); `extract_temp` kräver `sensor.*` + temp |
| **`40030`** (S-serie `Curve Offset` klimatsystem 2 vs F-serie `BT50`) | `40030` = rumsgivare på F-serie; på S-serie hör `40030` till klimatsystem 2 (kurvjustering S1 är `40031`) | `curve_offset_s1` kräver `number.*` + offsetsemantik (ej `°C`/temp); okänd `number.myuplink_unrelated_parameter` spärras på serversidan |
| **`40940`** (myUplink/S-serie `DM`) | Exponeras ofta enbart som skrivbart `number.*` (`current value`) | Märks som **omätt (`~... GM`)**, utesluts från automatiska GM-triggers och historik |
| **`1577`/`1585`/`2166` (COP, S-serie)** | Dokumenterade i Nibes officiella M12676EN (TIF EN 2512), men live-närvaro per modell/firmware varierar (2166 saknas på vissa modeller) | Ej implementerade i NibePilot ännu (`cop_available` false för alla modeller); COP döljs tyst tills testarbekräftelse finns (planerat 1.9.14) |
| **`1083`/`1087` (kompressorstarter/drifttid, S-serie)** | Bekräftade i M12676EN (s32, h), men live-exponering per modell/firmware overifierad | Ej implementerade som entiteter ännu (E4); planeras tillsammans med COP i 1.9.14 efter testarbekräftelse |
| **`44300`/`44308` (levererad värme, F-serie)** | Listade i tredjepartskällor (openHAB-binding, ModbusCloud-guide); inget officiellt MODBUS 40-dokument läst direkt | Overifierade; får aldrig användas som elförbrukning (termiska kWh, inte elinsats) |
| **`40063` & `32134`** (`hw_stop_normal` S-serie, `fan_speed_mode` S735) | Varierar mellan firmware (`3xxxx` är normalt skrivskyddade i Modbus TCP) | Saknas i `verified_registers`; `number.*` kräver verifierad semantik + explicita steggränser före skrivning |
| **Overifierade skrivmål i UI-fliken *Alla*** | Användaren kan i nödfall välja valfri entitet manuellt i *Alla*-fliken | Läsentiteter kan visas med varning (`Overifierad`), men **skrivmål utan verifierad semantik/register blockeras helt på serversidan** (`validate_write_target()` / `SafetyValidator`) med **0 HA-skrivningar** |
| **Klimatsystem S1–S4 (`_s1.._s4`)** | Flera generiska mönster matchar både `offset`/`heat_curve` och t.ex. `curve_offset_s2`, eller register kan kopplas mot entitet med annat system i namnet | Gemensam kontroll (`check_climate_system_match()` i backend & `passesClimateSystemMatch()` i frontend) jämför fältets suffix (`_s1`..`_s4`) och `pump_profile.climate_systems`: uttryckligt annat system eller saknad `climate_systems`-kontext avvisas alltid fail-closed. Vid `climate_systems = 1` tillåts generiska namn utan systemmarkör; vid `climate_systems > 1` krävs antingen uttrycklig systemmarkör (`S1`–`S4` / `climate_system_1..4` m.fl.) eller ett verifierat kretsregister, annars markeras entiteten som overifierad i UI och blockeras fail-closed på serversidan med **0 HA-skrivningar** |

---

## 5. Funktioner som döljs eller inaktiveras dynamiskt

- **On/Off vs Inverter:** `compressor_state` (`43427`) används för `on_off`, `compressor_freq` (`Hz`) för `inverter`. `dm_start_heating` visas på `on_off` (inkl. kompressorcyklingsrådgivaren) men döljs som standard på `inverter` om inte *Snabbstart GM* är påslaget eller fältet redan är mappat. Fläktregeln `low_cpr_enabled` döljs och spärras på `on_off`.
- **Bergvärme vs Frånluft vs Luft/Vatten:**
  - **Frånluft (`f370`, `f470`, `f730`, `f750`, `s735`):** Döljer borrhål (`has_flm`, `boreholes`), KB `BT10`/`BT11`/`GP2` och `BT16`; visar *Ventilation*, `BT20`/`BT21`, `fan_speed_mode`, `co2_sensor`, `humidity_sensor`.
  - **Luft/Vatten (`f2040_vvm`–`smo_s40`):** Döljer FLM, borrhål/KB och fläktstyrning; visar `BT16`, dubbla elmätare (**Innedel + Utedel**) och `integrated_hw`-notis för `f_smo`/`smo_s40`.
  - **Bergvärme (`f1145`–`s1256`):** Visar borrhål 1–2 och `BT10`/`BT11`/`GP2`; döljer `BT16` och fläktstyrning utan `has_flm`.
- **Klimatsystem (`1–4`) & Borrhål (`1–2`):** Fält för S2–S4 respektive Borrhål 2 döljs när `climate_systems < 2..4` eller `boreholes < 2`.

---

## 6. Testtäckning (verifieringsnivå)

- **Automatiserade tester (`tests/`, 138 tester i 1.9.13):** Täcker samtliga **22 konkreta katalogmodeller + `custom`** (alla 23 poster i `PUMP_MODELS`) korsade med alla anslutningsprofiler (`nibegw`, `modbus_tcp`, `myuplink`, `auto`) för `resolve_mapping_profile()` och `model_supports_rmu40()`, samt funktions-/regressionstester med **mockade Home Assistant-entiteter** för representativa modeller i varje pumpfamilj (`f1245`, `f750`, `s1256`, `s735`, `f2120_vvm`, `smo_s40`, `custom`), kollisionsfall (`40012`, `40018`, `40026`, `40030`, `40159`) och fail-closed-skrivspärrar.
- **Begränsning:** Samtliga 22 fysiska värmepumpsmodeller är **inte** testade mot riktig hårdvara. Verklig verifiering utanför mockade tester begränsas till användarobservationer (bl.a. S1256, F1245/F750 och VVM S325). Kontrollera alltid din pumps egna entiteter/Modbus-export innan skarp styrning aktiveras.
