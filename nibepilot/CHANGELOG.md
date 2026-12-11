# Changelog – NibePilot

## 1.9.12 (2026-12-11) — Rensningen vid start sparas till disk så varningarna inte återkommer

- **Varför (rapporterat på F1245 + NibeGW):** 1.9.11 rensade lagrade mappningar för avstängda funktioner (t.ex. `brine_in_2`/`brine_out_2`, andra borrhålet) och felaktig grid-CO₂-mappning — men bara i minnet. Filen på disk skrevs aldrig om, så vid varje omstart lästes de gamla mappningarna in igen, rensades igen och varningarna visades igen. Att spara i gränssnittet och starta om hjälpte inte.
- **Rensningen sparas nu direkt vid start:** När laddningen tar bort något skrivs den rensade configen till disk atomiskt (samma skrivmekanism som vid sparande). Varningarna visas alltså en gång — den start då rensningen sker — och är borta vid nästa start. Gäller både normal laddning och sanering av ogiltig config. Ett misslyckat skrivfel kraschar aldrig starten; då återkommer varningarna bara tills ett senare sparande lyckas.
- **Sparande kan inte längre återinföra en stale-mappning:** Samma rensning körs nu även i `ConfigStore.update()` innan sparande, så ett sparande från gränssnittet (t.ex. ett utkast som fortfarande håller det gamla värdet) inte kan skriva tillbaka en mappning som laddningen just rensat.
- **Oförändrat:** Rensningen tar bara bort mappningar som 1.9.11 redan tog bort — inga nya rensningsregler. Fail-closed-beteendet, runtime-valideringen av CO₂-värdet (200…10000 ppm), gating-villkoren och info-texterna är orörda.
- **Efter uppgraderingen:** Uppdatera till 1.9.12 och starta om tillägget en gång — de återkommande rensningsvarningarna ska då vara borta vid nästa start.

## 1.9.11 (2026-12-11) — Fält för avstängda funktioner mappas inte längre + felaktig CO₂-mappning rensas automatiskt

- **Varför (rapporterat på F1245 + NibeGW):** `co2_sensor` pekade på elnätsensorn `sensor.electricity_maps_co2_intensitet`. Användaren rensade all mappning och började från 0, men sensorn kom tillbaka — inte för att discovery valde den igen (1.9.10-excludet fungerade i backend), utan för att fältet "CO₂-givare (ppm)" är dolt för pumpar utan ventilation, så "rensa allt" kunde inte tömma det: det dolda värdet levde kvar i utkastet, discovery fyller bara tomma nycklar, och sparandet skrev tillbaka det. Dessutom rekommenderade frontend-pickern fortfarande elnätsensorn under "Rekommenderade" för CO₂-fältet.
- **Fält för avstängda funktioner mappas inte alls:** Discovery hoppar nu över varje nyckel vars funktion är avstängd — samma villkor som styr om fältet visas i gränssnittet. Gäller CO₂/fukt/frånluft/avluft/fläkt (kräver ventilation, frånluft/FLM), S2–S4-fält (kräver klimatsystem 2/3/4), köldbärare (kräver bergvärme; borrhål 2 kräver 2 borrhål), förångare + andra effektmätaren (kräver luft/vatten), `compressor_state` (kräver on/off-kompressor), `compressor_freq` (kräver inverter), `dm_start_heating` (kräver on/off-kompressor eller fast-start), RMU-40 (kräver RMU-40 påslaget + NibeGW + F-serie) samt `hotwater_period`/`hw_stop_*` (kräver VV-AI). Slår du på funktionen mappar du om fältet, via ny discovery eller för hand.
- **Lagrad felmappning rensas automatiskt vid laddning:** En lagrad `co2_sensor` som pekar på en elnäts-/intensitetssensor (`electricity_maps`, intensitet/intensity, elnät/grid) töms vid start, liksom varje lagrad mappning för en just nu avstängd funktion — med tydlig logg och synlig varning i Diagnostik & Logg (inte tyst). Harmlös rensning tvingar inte till simulering. **Efter uppgraderingen:** felmappningen ska vara borta automatiskt; du behöver inte längre slå på ventilation för att kunna rensa den.
- **Fältet visas alltid när det finns en lagrad mappning:** Ett gated fält med ifyllt värde visas nu i System & Entiteter/guiden även när funktionen är av — så att en felmappning alltid går att tömma i gränssnittet. Fältet är fortfarande dolt som standard för pumpar utan ventilation när det är tomt.
- **Info-texter berättar vad som krävs:** Varje gated fält har nu en kort förutsättning i sin info-text (t.ex. CO₂-givare: "kräver ventilation, frånluft/FLM"; S2–S4: "kräver klimatsystem 2/3/4").
- **Frontend-pickern:** Elnäts-/intensitetssensorer rekommenderas inte längre som `co2_sensor` (samma uteslutning som backend).
- **Oförändrat:** Runtime-valideringen av CO2-värdet (200…10000 ppm) är orörd, liksom övriga fält och funktioner.

## 1.9.10 (2026-12-11) — Kurvjustering med °C fungerar igen + CO2-discovery plockar inte längre elnätsintensitet

- **Kurvjustering avstängd sedan 1.9.7 (rapporterad på F1245 + NibeGW):** Valideringen för `curve_offset_s1–s4` förbjöd enheten °C, men den verkliga entiteten från Nibe-integrationen (`number.heat_offset_s1_47011`, register 47011) rapporterar `unit_of_measurement: °C` — så båda kurvjusteringarna inaktiverades i Diagnostiken och kurvstyrningen slutade fungera. °C är nu tillåtet för kurvjustering (värdeintervallet −15…15 skyddar fortfarande värdet). **Efter uppgraderingen:** kör om upptäckten i startguiden och kontrollera att profilen visas som verifierad och att kurvjusteringen inte längre står som inaktiverad i Diagnostik & Logg innan du slår på skarp drift.
- **Kurvjustering S4 ska vara tom vid ett klimatsystem:** Om `curve_offset_s4` pekar på samma entitet som S1 (47011) är det en gammal manuell mappning, inte ett discovery-fel — discovery tilldelar aldrig 47011 till S4 (verifierat register för S4 är 47008) och profilsvalideringen avvisar det. Töm S4 om du bara har ett klimatsystem.
- **CO2-discovery:** Elnätets CO2-intensitet (t.ex. `sensor.electricity_maps_co2_intensitet`, 37 g/kWh — ett normalt svenskt värde) valdes felaktigt som `co2_sensor`, vars spec gäller inomhus-CO2 i ppm (200…10000). Intensitetssensorer (`electricity_maps`, intensitet/intensity, elnät/grid) väljs nu aldrig som `co2_sensor`. Runtime-valideringen av CO2-värdet (200…10000 ppm) är oförändrad.
- **Utredning, ej ändrat i 1.9.10 — kompressorstarter:** `compressor_starts`/`compressor_starts_24h` beräknas i NibePilot från startövergångar (kompressorstatus 43427 / frekvens > 5 Hz), inte från ett register — därför finns ingen `compressor_starts`-entitet att mappa. Livstidsräknaren i pumpen är register **43416** för F-serien (S-serien har modellspecifika register, t.ex. 1083 för S1155/S1255/S1156/S1256), men den matas inte in i 24h-statistiken. Om 24h-starterna ser fel ut, kontrollera att `compressor_state` (43427) är mappad och verifierad.

## 1.9.9 (2026-12-10) — myUplink-användare med `"auto"` migreras inte längre fel till Modbus TCP

- **Regressionsfix (rapporterad efter 1.9.8):** En S-serie-användare med myUplink och `connection_type: "auto"` (F2050 + VVM S325) tappade alla entiteter och grafer efter 1.9.8, eftersom `"auto"` migrerades blint till modellens standardanslutning `modbus_tcp` och myUplink-entiteterna sedan misslyckades i profilsvalideringen. Migreringen kollar nu först om de redan konfigurerade entiteterna bär spår av myUplink (namnbaserade parametrar som `current value`, `comfort mode`, `climate_system_1`, `supply line` — utan registernummer) och migrerar då till `"myuplink"` i stället. Utan sådana spår gäller modellens standard som förr. `/api/discover` sparar dessutom en entydigt upptäckt profil även när upptäckten kördes med `"auto"` och den lagrade anslutningen redan är en (möjligen fel) migreringsgissning — live-bevis från HA vinner då över gissningen.
- **Känd begränsning:** En helt tom config, eller en config vars enda ifyllda entiteter är rena register-ID:n (t.ex. `sensor.degree_minutes_40012`, som är giltigt under både modbus_tcp och myuplink), kan inte avgöra myUplink automatiskt — då gäller modellens standard och användaren måste fortfarande välja `myuplink` explicit i guiden.
- **Varningen från 1.9.8 gäller därför inte längre som huvudregel:** myUplink-användare med ifyllda entiteter uppgraderas nu utan manuellt val. Explicit val i guiden fungerar fortfarande som förr.

## 1.9.8 (2026-12-10) — Fixar för P1 + P2 i v1.9.7

> ⚠️ **VIKTIGT FÖRE UPPGRADERING — myUplink-användare, läs detta först:**
> Har du en S-serie-pump som du styr **enbart via myUplink** (molnet, ingen lokal Modbus TCP) och har `connection_type: "auto"` i din config?
> Då migreras `"auto"` nu automatiskt till pumpmodellens standardanslutning — för S-serien är det **`modbus_tcp`**, inte myUplink.
> **Du måste därför välja `myuplink` explicit i startguiden efter uppgraderingen**, annars försöker NibePilot validera mot Modbus TCP-profilen och dina myUplink-entiteter blir overifierade (inga skrivningar).
> Kör du redan `myuplink` explicit, eller F-serie via NibeGW, påverkas du inte av detta.
> Kontrollera efter uppgradering att profilen visas som verifierad i UI:t innan du slår på skarp drift.
>
> *Uppdatering i 1.9.9: varningen ovan gäller inte längre för myUplink-användare med ifyllda entiteter — migreringen känner igen myUplink automatiskt. Den gäller bara om configen är helt tom på entiteter eller bara innehåller rena register-ID:n.*

- **P1: `connection_type: "auto"` blockerar inte längre alla skrivningar:** Vid laddning/uppdatering migreras `"auto"` till pumpmodellens standardanslutning (F1245 → `nibegw`, S1256 → `modbus_tcp`) så profilen verifieras. Anpassad/okänd modell behåller `"auto"` (fail-closed, tvetydig). När `/api/discover` entydigt hittar en profil för en lagrad `"auto"`-config sparas även den upptäckta anslutningen och serien (lokala profiler kräver känd serie). **OBS myUplink:** S-serie-användare som enbart kör myUplink migreras till `modbus_tcp` — välj `myuplink` explicit i guiden (se varningen ovan). *Från 1.9.9: migreringen känner igen myUplink-entiteter automatiskt, så explicit val behövs bara om configen saknar entiteter eller bara har rena register-ID:n.*
- **P2: Failsafe-återställning via senast verifierade snapshot-profil:** Backup-snapshoten sparar nu vilken anslutningsprofil som var verifierad vid tillfället (`profile_id`/`connection_type`/`pump_series`/`model_id`). När nuvarande profil är overifierad men snapshoten har en verifierad profil för samma pump/modell/serie körs återställningen mot den profilen (med tydlig loggning i logg och beslutshistorik) i stället för att lämna pumpen i ändrat läge. Single-writer-skydd och larmspärr gäller fortfarande, och snapshot utan sparad profil blockeras som förr.
- **P2: Fläktstyrning via `number.*` med min > 0:** En diskret fläktentitet med intervall t.ex. `1–4` skrivs nu (önskad hastighet kläms till `[min, max]`) i stället för att hoppas över helt. Intervall med saknade/negativa/inverterade gränser eller `max > 4` spärras fortfarande.
- **P2: Harmlösa laddningsvarningar tvingar inte längre till simulering:** Endast säkerhetsrelevanta varningar vid laddning av `config.json` (`safety`, `pump_profile`, `entities`, `rmu40`, `pump_settings`, `indoor`, `operation_mode`, backup-snapshot, korrupt JSON) tvingar `operation_mode` till `simulation`. Harmlösa fältfel (t.ex. `location`, språk, priskälla) saneras till standardvärde och varningen syns via `load_warnings`/`config_warnings` som förr.

## 1.9.7 (2026-12-09) — Separata anslutningsprofiler, fail-closed skriv- & klimatsystemsskydd och härdad HTTP-server

- **Backup-återställning & strikt boolean-validering:** `/api/backup/restore` och failsafe-återställning går enbart via centrala `SafetyValidator` (`restore_write_block_reason()`, single-writer-skydd, larmspärr och verifierad profil) och aktiverar aldrig skarp drift automatiskt. `/api/quick_modes` och `/api/mode` kräver strikta JSON-booleans (`"false"`/`"0"`/`1` samt `NaN`/`Infinity` avvisas med HTTP `400`).
- **Gemensam entitetsspecifikation & separata anslutningsprofiler (`entity_specs.py`, `docs/modellmatris.md`):** Stram isolering mellan **NibeGW / MODBUS 40 / RCU (F-serie)**, **Modbus TCP (S-serie)** och **myUplink** med källhänvisningar per registergrupp. Okänd pumpserie (`custom` + `pump_series="auto"`) på lokala enserieprofiler markeras som overifierad (`unknown_pump_series`) med 0 HA-skrivningar. S1256 `sensor.degree_minutes_40012` (`DM`) fungerar i `myuplink` medan `40159`-switchar och `Hz`-sensorer spärras från `dm_start_heating` (dold som standard på inverter).
- **Fail-closed skrivspärr & klimatsystemsskydd (`S1`–`S4`):** `validate_write_target()` spärrar overifierade skrivmål (t.ex. okända `number.*` i *Alla*-fliken) på serversidan, och alla Nibe-skrivhjälpare kräver obligatorisk `_WRITE_CTX`-kontext (med bortalägesbrytaren `away_mode_entity` isolerad separat). Klimatsystemskontrollen (`check_climate_system_match()` & UI) förhindrar `S1`–`S4`-förväxlingar, kräver uttrycklig systemmarkör eller verifierat kretsregister vid flera klimatsystem, och är fail-closed när `climate_systems` saknas (med bibehållet stöd för generiska namn vid `climate_systems = 1`).
- **Härdad HTTP-server (`main.py`):** Tidig autentisering och Ingress-kontroll körs direkt efter headers före body-läsning (undantag endast för `GET /api/health`), chunked trailers och total requesttid (`408`) är begränsade, frontend-filer kontrolleras med `Path.relative_to()`, och ohanterade `500`-fel returnerar generisk JSON utan interna detaljer.
- **Startguide & konfigurationsbevarande:** Entitetsväljaren i Startguiden läser guidens aktuella val för modell, anslutning och antal klimatsystem, och fältvis sanering bevarar giltiga användarinställningar vid enstaka felaktiga fält i `config.json`.

## 1.9.6 (2026-12-09) — Komplett konfigurationsvalidering för `pump_profile` (HTTP 400)

- **Strikt typkontroll för `pump_profile`:** `ConfigStore.update()` validerar nu hela patchen mot konfigurationsschemat innan sammanslagning och normalisering, och `_normalize_pump_profile()` avvisar icke-objekt (`str`, `null`, lista, tal, `bool`) med `ValueError` i stället för `AttributeError`.
- **Säkrare felmappning (`HTTP 400`):** `/api/config` (och övriga JSON-endpoints) fångar även `AttributeError` och svarar `400 Bad Request` i stället för `500`, med regressionstester för både ogiltig och giltig `pump_profile`.

## 1.9.5 (2026-12-08) — Säkrare RMU-40 UDP, prismedveten VV-AI-fallback, omätt GM-skydd & skarpare validering

- **RMU-40 UDP-skydd:** `apply_controls()` konverterar inte längre icke-numeriska eller feltypade UDP-portar utanför `try/except`, och `_send_rmu40_nibegw_udp()` avvisar `bool`, decimaltal och `NaN`/`Inf` utan att krascha styrcykeln.
- **Prismedveten VV-AI-fallback:** När en oinlärd veckodag saknar profil och `vv_ai_use_price` är aktivt följer både realtidsstyrningen (`_eval_hotwater()`) och 36h-schemat elprisläget (i stället för fast *Normal*), med bevarat komfortgolv (`min_comfort_temp_c`).
- **Omätt gradminut-skydd & graf-luckor:** Gradminuter hämtade via skrivbar `number.*`-entitet märks nu med `degree_minutes_is_measured = False` (och en `unavailable` mätgivare ersätts inte av skrivregistret). Omätt värde triggar inte snabbstart GM, GM-broms eller Elpatronvaktens GM-gräns, sparas inte som mätt värde i historiken och visas tydligt som omätt (`~... GM`) i gränssnittet. Historik- och inomhusgraferna lämnar nu riktiga luckor för saknade värden i stället för att rita `0`.
- **Skärpt validering, cache-utgång & HTTP 400:** `ConfigStore._load()` validerar även giltig JSON mot schemat/intervall och säkerhetskopierar trasigt innehåll; `ConfigStore.update()` avvisar okända nycklar (`400 Bad Request`) och täcker samtliga numeriska fält i `_RANGE_RULES`. `_ensure_entity_cached()` och `list_entities()` spårar cacheålder (`300 s`, fail-closed), `"unknown"` blockeras vid skrivning (och `compressor_state = unknown/unavailable` faller tillbaka till frekvens/prio), `_sync_pump_readbacks_into_config()` isolerar ogiltiga HA-återläsningar utan att krascha cykeln, och ogiltiga query/API-värden ger `400` i stället för `500`.

## 1.9.4 (2026-12-07) — Gradminuter-fallback, VV-AI-förbättringar & robustare config/HA-skrivningar

- **Gradminuter-fallback (`degree_minutes_write` → `degree_minutes`):** När S-serien via myUplink bara exponerar gradminuter som skrivbar `number.*`-entitet fylls både *Gradminuter Skrivbar* och *Gradminuter Sensor* automatiskt (och `read_telemetry()` läser från `degree_minutes_write` om `degree_minutes` lämnats tom).
- **Skydd mot tidsstämpel- och icke-numeriska sensorer som `Elprissensor`:** Både auto-upptäckten och den sökbara entitetsväljaren filtrerar bort tidsstämplar (t.ex. `sensor.elpriser_se3` med ISO-tid utan prislista) och icke-numeriska sensorer, men släpper fortsatt igenom prisgivare som har `raw_today`/`today`/`prices`-attribut.
- **Snyggare statusbrickor (`.ent-live-pill`):** Långa entitetstillstånd klipps med ellipsis (`...`) i stället för att sticka ut utanför kortet, med fulltext i hover-tooltip.
- **Strikt config-validering & `400 Bad Request`:** `/api/config`, `ConfigStore.update()` och API-anrop med trasig JSON/ogiltiga query-parametrar validerar typer, enum-värden, `NaN`/`inf` och intervall och returnerar `400 Bad Request` utan att spara trasig konfiguration.
- **Säkerhetskopia av korrupt `config.json`:** Vid läsfel loggas felet tydligt och den trasiga filen sparas undan som `config.corrupt.<tidsstämpel>.json` innan fallback till standardvärden.
- **Fail-closed cache-miss-hämtning före skrivning:** `_set_number_if_changed()`, `_trigger_entity_if_changed()` och `_select_option_fuzzy_if_changed()` hämtar entiteten från HA via `_ensure_entity_cached()` vid cache-miss och avbryter skrivningen helt om entiteten inte går att läsa (när HA är ansluten) så `min`/`max`/`step`-klämning och `unavailable`-spärr aldrig kringgås.
- **Härdad Tibber-cache & RMU-40 UDP:** Tibber API-cache använder SHA-256-hashad nyckel, och `_send_rmu40_nibegw_udp()` validerar mål-IP/värdnamn, port (`1–65535`) och temperaturintervall innan paket skickas.
- **VV-AI Normal-reservläge per veckodag:** Tills en given veckodag når dagtröskeln och får en planerad laddningstopp faller VV-AI tillbaka till Nibes vanliga Normal-läge (utan blockering av `Period HW`) i stället för `blocked`, även i 24h-schemat. En enstaka planerad dag blockerar alltså inte övriga veckodagar.
- **Skarpare andra-topp-detektion i VV-AI:** Andra dagliga laddningstoppen kräver nu både en verklig lokal topp och en tydlig dal emellan mot huvudtoppen så utdragen förbrukning inte delas i två onödiga laddfönster.

## 1.9.3 (2026-12-07) — Två elmätare för luft/vatten, sökbar entitetsväljare & S-serie/myUplink-fixar

- **Två pump-elmätare för luft/vatten (`pump_power_sensor` + `pump_power_sensor_2`):** Separat stöd för **Innedel** och **Utedel** (t.ex. två Shelly 3EM) som summeras till `pump_power_kw` och visas uppdelat (`M1` + `M2`) under *Diagnostik → Effekt just nu*. Skyddar mot dubbelräkning och räknar fail-closed (`None`) om någon av två konfigurerade mätare blir `unavailable` så historik/kostnad aldrig snedvrids. Auto-upptäckten skiljer på innedel/utedel, ignorerar fas-/skeneffekt och undviker att husmätaren fångar pumpens Shelly.
- **Ny sökbar & filtrerad entitetsväljare:** Ersätter webbläsarens inbyggda `<datalist>` med en egen sökbar lista (flikarna *Rekommenderade* / *Alla*, fleroordssökning, `×`-knapp, automatisk fallback och `20 s` `/states`-timeout). Rekommendationerna filtrerar strikt på domän, `device_class` och enhet (effektfält visar bara `W`/`kW`, rumsgivare bara temperaturer osv.).
- **S-serie & myUplink-auto-upptäckt:** Spärrar givarkalibreringar som `BT12` och kyl-offsets från `Kurvjustering S1–S4`, exkluderar `EB101-BT28` från `BT1 Utetemperatur`, `BT63` från elpatroneffekt och `All sub units operating prio` från huvudprioritet.
- **Uppdaterad modellkatalog (23 modeller):** Lade till **Nibe F2050 + VVM 310/320/325/500** (`f_series`) och **Nibe F2050 + VVM S320/S325/S500** (`s_series`), samt `F2050` i **SMO 20/40** / **SMO S40** och `VVM 310` i **Nibe F2120 + VVM 310/320/325/500**.

## 1.9.2 (2026-12-06) — Ingress-sparningsfix (405), säkrare HA-skrivningar (HTTP 500-skydd) & Buy Me a Coffee

- **Ingress-sparningsfix (`405 Method Not Allowed`):** Injicerar `<base href="<x-ingress-path>/" />` i `index.html`, upplöser `./api/*` säkert via `resolveApiUrl()` även utan avslutande `/`, tillåter `POST`/`PUT`/`PATCH` samt avslutande `/` på `/api/config`, avkodar `Transfer-Encoding: chunked` och visar tydlig feltoast om sparning skulle misslyckas.
- **Säkrare HA-skrivningar & HTTP 500-skydd:** Numeriska skrivningar begränsas automatiskt till entitetens `min`/`max` och snäpps till `step`, `unavailable`-entiteter hoppas över, varje entitet skrivs isolerat så ett fel inte stoppar övriga kontroller, och HA:s feldetaljer loggas med exponentiell backoff (`120–900 s`) som nollställs automatiskt när konfiguration sparas.
- **Stöd projektet (Buy Me a Coffee):** Lade till en diskret **Bjud på en kaffe / Buy me a coffee**-länk längst ned i sidomenyn (`https://buymeacoffee.com/s9awgntjrj`), i `README.md` och i `.github/FUNDING.yml`.

## 1.9.1 (2026-12-06) — Live "Nu"-linje i 36h-grafer, skarpare elmätartäckning & ärligare rådgivare

- **36-timmarsgrafer & tidsfönster:** Ny vertikal **"Nu HH:MM"**-markör och skuggad förfluten tid i både elpris- och vädergrafen (hanterar både 15-minuters- och timslots). Schemats fönster utökas från max 120 slots till `now - 1 h` .. `now + 36 h` (upp till 160 slots) så hela 36-timmarsprognosen syns även med kvartspriser.
- **Verklig elmätartäckning i Rådgivaren:** `get_runtime_stats_24h()` mäter nu antalet timmar som pumpens elmätare faktiskt levererat data (`pump_power_hours_24h`), skilt från övrig telemetri. Minst 18 h mätdata märks som *24h mätning*, 6–18 h som *skalad* och under 6 h faller tillbaka till beräknad schablon.
- **Ärligare besparings- & ΔT-etiketter:** Kostnadskorten visar tydligt att månadskostnad är *uppskattad*, priskortet jämför *Pumpens pris vs snitt* med motsvarande prisskillnad (utan att hävda orsakssamband), och summerad extra sparpotential har ett tak på 25 % med förtydligande om överlappning. Live-varningar för ΔT anger uttryckligen att de bygger på ett ögonblicksvärde.
- **Responsiv Diagnostik:** Tidszons- och KPI-värden i Diagnostik använder `.health-kpi-val` med flytande textstorlek, radbrytning och övergång från 5 till 3 kolumner under 1240 px.

## 1.9.0 (2026-12-06) — Bortaläge med hemkomsttid & smart förvärmning, förbättrad Auto-Discover & °C-skydd
- **Bortaläge med planerad hemkomst & smart förvärmning:** Valfri hemkomsttid (datum + klockslag) och brytare för **Automatisk förvärmning före hemkomst** under *Värmekurva & Läge → Sommarläge & Bortaläge*. Räknar ut förvärmningstid (`2–36 h`) utifrån golvvärme, kombination (`combo`) eller radiatorer, husets tröghet, temperatursänkning och utetemp (med Elpatronvakten fortsatt aktiv). Varmvattnet släpper ca `3 h` före hemkomst. Vid hemkomsttiden avslutas Bortaläget automatiskt och slår även av en kopplad HA-entitet (`input_boolean`/`switch`).
- **Förbättrad Auto-Discover vid byte av anslutning (t.ex. myUplink → Modbus):** Hämtar en färsk entitetslista från Home Assistant i samband med sökningen, ersätter gamla Nibe-entiteter med nya träffar (medan husets egna givare skyddas) och visar en tydlig notis om `0` aktiva Nibe-entiteter hittas i HA.
- **Tydligare placering & `°C`-skydd för `47394`/`47402`:** `Nibe rumsgivarstyrning` (`47394`) och `Nibe rumsgivarfaktor` (`47402`) flyttades från *5. Husets givare* till *3. Pumpar, Kompressor & Drift* med tydlig märkning (*valfri Nibe-spärrkontroll, ej termometer*). Råkar en temperaturgivare (`°C`) ändå klistras in där ignoreras den automatiskt i stället för att spärra kurvjusteringen, och en varning visas under Diagnostik.
- **Snyggare Diagnostik-vy:** *Effekt just nu* visar `Pump: X.XX kW` tydligt och använder en balanserad 5-kolumnslayout (`.health-grid-5`) när elmätare är kopplad.

## 1.8.0 (2026-12-06) — Dynamisk modellkatalog, dubbla elmätare, S-serie/myUplink & säker larmkvittering
- **Dynamisk Nibe-modellkatalog (21 modeller) & serieanpassade register:** Grupperad modellväljare i Startguiden och *System & Entiteter* för Bergvärme (F-serie `F1145`/`F1245`/`F1155`/`F1255`/`F1345`/`F1355` och S-serie `S1155`/`S1156`/`S1255`/`S1256`), Frånluft (`F370`/`F470`/`F730`/`F750`/`S735`) och Luft/Vatten (`F2040`/`F2120`/`S2125` + `VVM`/`SMO`/`SMO S40`). Pumptyp, kompressortyp, registertips och auto-upptäckt anpassas automatiskt för F-serie (`4xxxx`) vs S-serie (`3xxxx`/`4xxxx`), inklusive kollisionsskydd för delade register (`40018`, `40026`, `40030`, `40056`, `30020`/`30021`/`32134`), svenska S-serie-varmvattenlägen (`Liten`/`Medel`/`Stor`/`3 timmar`) och RMU S40-notis.
- **Dubbla elmätare (Hus + Värmepump):** Ny entitet **Elmätare värmepump** (`pump_power_sensor`, t.ex. Shelly 3EM / Shelly Pro 3EM på F-serien eller inbyggd EM på S-serien) parallellt med **Effektmätare hus** (Tibber Pulse / HomeWizard P1). Ger anti-ping-pong-låsning vid solöverskott, uppdelning hus/pump i Effektvakten, live-effektruta i Diagnostik, verklig mätt `pump_kwh` & `pump_cost_sek` i dygnsdatabasen och CSV-export, samt mätt dygnskostnad i Rådgivaren (visas som *mätt* efter minst 18 h historik, annars *skalad* från faktisk mättid).
- **S1256 / myUplink-upptäckt:** Prioriterar `binary_sensor.*_alarm` före `sensor.*_alarm_number` på myUplink/S-serien (undviker kvarhängande larmkod som `688`) och exkluderar max-/min-gränser (`maximum_allowable_calculated_supply`) så `calculated_supply_climate_system_1` alltid väljs som beräknad framledning.
- **Säker larmkvittering per aktiv kod:** Numeriska larmkoder kan kvitteras direkt i larmbannern för pågående larmhändelse och återaktiveras under Diagnostik. Kvittering gäller bara exakt aktiv kod (andra/nya koder stoppar alltid driften), rensas automatiskt när givaren återgår till OK, och är spärrad för binära larmgivare (`binary_sensor`).
- **Läsbarhet i ljust tema:** Förbättrad kontrast på röd larmbanner och larmlista (`.alarm-banner`, `.alert-item.alert-danger`/`.alert-warning`/`.alert-info`) i ljust läge.

## 1.7.1 (2026-12-06) — S-serie & myUplink: Larm- och givarupptäckt
- **S-serie Modbus-register (`S1155` / `S1255` / `S1256`):** Auto-upptäckten känner nu igen S-seriens register för larm (`31976` / `1975`), framledning (`30005`), retur (`30007`), varmvatten topp/laddning (`30008` / `30009`), köldbärare in/ut (`30010` / `30011`), prioritet (`31029`) och extra varmvatten (`40697`), samtidigt som kylgradminuter filtreras bort.
- **myUplink & binär larmgivare:** Stöd för `binary_sensor.*_alarm` (`off`/`on`) så både S-serien och myUplink visar riktigt larmstatus i stället för att falla tillbaka på fel sensor.
- **Skarpare larmfilter & tydligare larmbanner:** `alarm_number` kräver nu en Nibe/myUplink-entitet (eller uttryckligt larmregister `45001`/`31976`) utan fysisk enhet, vilket hindrar att ovidkommande HA-givare råkar ge falska larmkoder (t.ex. `688`). Larmbannern, diagnostiken och skrivspärren visar den faktiska entitetens ID i stället för hårdkodade `(45001)`.

## 1.7.0 (2026-12-06) — Långtidshistorik, Borrhålstrend & CSV-export
- **Permanent dygnsdatabas (`daily_summary` i SQLite WAL):** Sparar dygnsstatistik i flera år (~100 KB/år) innan 7-dagars rådata rensas: utetemp (snitt/min/max), borrhål 1 & 2 (KB in/ut snitt & min under drift), ΔT KB & VB, värme-, varmvatten- och elpatrontimmar, kompressorstarter samt snitt- vs driftelpris.
- **Långtidsgraf & tabell under Diagnostik & Logg:** Nytt kort med periodval (**30d / 90d / 1 år / Alla**), sammanfattningskort (borrhålsmin, ΔT, drifttimmar, sparat elpris & databasstorlek), interaktiv trendgraf och hopfällbar dygnstabell.
- **CSV-export:** Två nya nedladdningsknappar (**⬇ Dygnsdata (CSV)** och **⬇ 7d Rådata (CSV)**) med UTF-8 BOM så filerna öppnas snyggt direkt i Excel.

## 1.6.0 (2026-12-06) — Inga påhittade priser i skarp drift
- **Pris och väder** i Skarp drift använder bara riktig data eller den cache som fortfarande gäller. Ett avbrott mot Tibber, elprisetjustnu.se eller Open-Meteo styr inte pumpen på en påhittad kurva.
- **Solöverskott, effektvakt, bortaläge och sommarläge** räknas som automatisk styrning, så pumpens tillbakalästa kurvjustering sparas inte som nytt grundläge.
- **Stopp/Blockerad** på varmvatten skriver period 0. Saknas det registret skrivs Ekonomi i stället, så pumpen inte ligger kvar i Lyx under den dyraste timmen.
- **36-timmarsgrafen** räknar väderpåslaget mot prognosen för den timmen. Sommarläge på en lista matchar Endast varmvatten utan att en kort siffra träffar fel alternativ.
- HA-väder utan prognosattribut hämtas via `weather.get_forecasts`. Avstängning och sparade inställningar återställer inte pumpen när en annan styrning är markerad aktiv.
- **Okänd larmstatus** (saknad, unknown eller unavailable på en kopplad larmgivare) pausar skrivningar. Ingen kopplad larmgivare räknas fortfarande som inget larm.
- **Återställning** fortsätter med övriga värden om ett skrivfel inträffar och talar om vilka som inte kom tillbaka.
- En satt gräns för kurvändring per skrivning blockerar kurvskrivningen när den aktuella offseten inte går att läsa. Varmvatten, fläkt och zoner utan kurvmappning eller med rumsgivare påverkas inte. En kopplad utegivare som saknas eller är unavailable räknas som föråldrad.
- Körning med `HA_TOKEN` utanför tillägget lyssnar bara på localhost. Ett öppet gränssnitt kräver då HA-tokenen. Tillägget i Home Assistant är oförändrat.
- **Innetemperaturens 15-minutersutjämning** nollställs inte när prisvakten läser samma tidpunkt en gång till.

## 1.5.9 (2026-12-06) — Samma skrivskydd på knappar och direktreglage
- **Manuell varmvattenboost, direktreglage och sommarläge** går inte längre förbi single-writer-skyddet eller ett aktivt Nibe-larm. Målentiteten måste vara rätt typ av Home Assistant-entitet.
- **Ingress** släpper bara igenom anrop från Home Assistants proxy. En klient kan inte längre ta sig in genom att skicka headern `X-Ingress-Path`.

## 1.5.8 (2026-12-05) — Rumsgivaren får inte tysta kurvan i smyg
- **Kontroll per klimatsystem:** NibePilot läser om rumsgivaren är invald att styra zonen (47394 och faktorn 47402, samma för S2–S4). Står den på Värme, eller är faktorn över 0, skrivs inte kurvjusteringen dit. Varmvatten och gradminuter fortsätter.
- **Varningen syns:** Diagnostik, beslutsloggen och inomhusfliken säger vilka zoner som hoppas över.

## 1.5.7 (2026-12-05) — Solöverskott från elmätaren
- **Lagrar export i huset:** När effektmätaren (Tibber Pulse, HomeWizard P1 eller liknande) visar att el går ut på nätet, och det håller i sig, höjs kurvan lite och varmvattnet kan gå upp ett steg. Elpatronen startas inte.
- **Samsas med elpris och elpatronvakt:** En prissänkning pausas medan det exporteras, men en redan hög billig timme staplas inte ovanpå. Nära tillsatsgränsen uteblir höjningen. Effektvakten vinner om huset samtidigt drar för mycket.

## 1.5.6 (2026-12-05) — Elpatronvakt för frånluft & kyla (F730/F750 m.fl.)
- **Pausar även prissänkning vid kyla eller låg GM:** När Elpatronvakten är på kan den nu även blockera elpris-sänkningar under en valbar utetemp (standard `-5 °C`) eller när gradminuterna redan ligger nära tillsatsgränsen. Då bygger inte dyra timmar upp värmeskuld som annars triggar elpatronen vid återhämtning — extra värdefullt för frånluftsvärmepumpar som F730 och F750.

## 1.5.5 (2026-12-05) — Två borrhål och valfri rensning av loggen
- **Ett eller två borrhål:** Startguiden och System har valet **Antal borrhål**. Med två hål visas in- och uttemperatur för båda på flödesschemat, och det finns rutor för det andra hålet.
- **Rensa loggen vid Skarp drift:** I bekräftelsen kan du kryssa i att beslutsloggen ska tömmas när skarp körning startar.
- **Manualen har hela NibeGW-gången:** Modbus 40, ESPHome, portarna 9999/9999/10000 och tabellerna över sensorer och reglage.

## 1.5.4 (2026-12-05) — Svenska prisnivåer & fix för text som stack utanför rutorna på Elpris-fliken
- **Läsliga prisnivåer:** `VERY_EXPENSIVE` / `VERY_CHEAP` visas nu som **Mycket dyrt** / **Dyrt** / **Normalt** / **Billigt** / **Mycket billigt** (och motsvarande på engelska).
- **Ingen överlappande text i toppremsorna:** `.live-mini-box` och `.live-mini-val` håller nu alltid texten snyggt inuti rutorna även i smalare Home Assistant-fönster.

## 1.5.3 (2026-12-05) — Backupen sparar bara värden som faktiskt lästes
- **En misslyckad avläsning blir inte en låst backup.** Saknas kurva, offset eller varmvattenläge försöker nästa start av Skarp drift igen, och redan sparade värden skrivs inte över.
- **Återställning rör bara det som finns i backupen.** En halv avläsning sätter inte varmvatten till Normal, period 20 eller värme PÅ. Svenska vallistor (`Ekonomi`, `Normal`, `Lyx`) matchas oavsett skiftläge.
- **Systempanelen visar backupen direkt** när Skarp drift slås på, och perioden visas utan fel enhet.

## 1.5.2 (2026-12-05) — Automatisk backup & exakt återställning av pumpens ursprungsinställningar
- **Automatisk backup före Skarp drift:** Första gången du slår på **Skarp drift** sparar NibePilot automatiskt en ögonblicksbild av värmepumpens nuvarande värden (kurva, grund-offset S1–S4, varmvattenläge, periodisk VV, värmespärr och stopptemperaturer).
- **Exakt återställning vid paus/avstängning:** När du pausar, växlar till Simuleringsläge, stoppar tillägget eller klickar **Återställ pumpens ursprung** under *System & Entiteter* skrivs dina exakta ursprungsvärden tillbaka (t.ex. Ekonomi-varmvatten om du hade det innan). Du kan även spara en ny backup när som helst med knappen **Spara backup nu**.

## 1.5.1 (2026-12-05) — myUplink träffar rätt givare
- **Beräknad framledning är värme, inte kyla:** `Calculated cooling supply` används inte längre som börvärde när pumpen har kylning. Framledning S1 tar BT2, inte klimatsystem 2 (BT61).
- **Gradminuter går att skriva:** Den skrivbara punkten som myUplink kallar `current value` (enhet DM) kopplas till gradminutskrivningen. `Start compressor`, som också är DM, lämnas ifred.
- **Kompressorstatus** med namnet `Status compressor` hittas, och energimätare i kWh (`including int. add. heat`) tas inte som elpatroneffekt.
- **Sommarläge** följer fortfarande `Allow heating` (47371), inte driftläget `op. mode`.

## 1.5.0 (2026-12-05) — Valbar anslutning: NibeGW (Lokal) eller myUplink (Moln/Distans)
- **Kopplingsväljare i Startguiden & System-fliken:** Välj mellan **NibeGW / Modbus (Lokal)**, **myUplink (Moln / Distans via Home Assistant)** eller **Auto** så att du kan köra NibePilots elpris-, väder-, inne- och VV-AI-optimering även på distans via Home Assistants inbyggda myUplink-integration.
- **Kopplingsanpassad Auto-upptäckt:** Auto-upptäckten prioriterar rätt entiteter utifrån ditt val (Modbus-register vid NibeGW vs myUplink-namn vid myUplink) och hoppar över NibeGW-specifika RMU-40-register i myUplink-läge.
- **Molnvänlig säkerhetsmotor i myUplink-läge:** Tvingar automatiskt minst 15 minuters skrivintervall mellan rutinmässiga skrivningar för att respektera myUplinks API-gränser och hoppar över lokal NibeGW RMU-40 UDP.

## 1.4.4 (2026-12-05) — Mobil-layout & Varmvatten KPI-fix
- **Ingen horisontell sid-overflow på mobil (390 px):** Låste grid-kolumner och kort (`minmax(0, 1fr)` / `min-width: 0`) så hela sidan sitter exakt inom mobilbredden och enbart flödesschemat skrollar i sidled inuti sin ram.
- **Luftigare 2×2 KPI-kort i tvåkolumnsvyer (bl.a. Varmvatten):** Nyckelvärden i halvbreda kort (`BT7`, `BT6`, `Aktivt varmvattenläge`, `VV-drifttid`) lägger sig nu i ett rymligt 2×2-rutnät utan avklippt text eller radbrytningar på värdena.

## 1.4.3 (2026-12-05) — Flödesschemat följer ljust och mörkt tema
- **Schemat är inte längre en nattpanel i ljust läge:** Bakgrund, borrhål, varmvatten och radiatorer följer temat. Pumpens skåp, display och insida är kvar som de ser ut, och rörens röda, orange och blå färger är samma i båda lägena.

## 1.4.2 (2026-12-05) — Automatiskt ljust/mörkt tema (Auto / Ljust / Mörkt)
- **Följer telefonen & systemet automatiskt (`◐ Auto`):** NibePilot startar nu som standard i `Auto`-läge som följer telefonens/datorns ljus- och mörkerläge live (`prefers-color-scheme`), inklusive i Home Assistant-appen på iOS/Android och när appen öppnas upp ur bakgrunden.
- **3-stegs temaknapp i sidomenyn:** Klicka på temaknappen längst ner i menyn för att växla mellan `◐ Auto`, `☀ Ljust` och `☾ Mörkt`. Grafer, systemkontroller och mobilens temafärg uppdateras direkt utan flimmer.

## 1.4.1 (2026-12-04) — 36h-grafen visar kurvan i rätt skala
- **Höger axel är bara kurvjustering (K):** Uteprognos och varmvattenläge påverkar inte längre skalan, så den orange kurvan syns som steg i stället för en platt linje. Förklaringen under grafen matchar det, och elpriset på Elpris-fliken står som `kr/kWh`.

## 1.4.0 (2026-12-04) — UX-lyft & renare gränssnitt
- **Kort statusrad enbart på Översikt:** Övriga flikar startar nu direkt med sitt innehåll utan dubblerad statusrad, och Översikt visar en ren sammanfattning (*Kurva · Elpris · VV*).
- **24h-grafen direkt under Nyckelvärden:** Tog bort den dubblerade modulremsan på Översikt (sidomenyns gröna prickar visar redan aktiva moduler) så drifthistoriken syns direkt utan lång scroll, med snabblägena rent nedanför.
- **Ren 2-axlad 36-timmarsgraf:** Vänster axel = elpris (`kr/kWh`), höger axel = enbart kurvjustering (`K`). Utetemperatur och VV-läge visas rent i tooltipen vid hovring.
- **Topprad som aldrig klipps i Home Assistant Ingress:** Språk (`SV / EN`) och tema (`☀ / ☾`) har flyttats ner i sidomenyns fot.
- **Bekräftelsedialog före *Skarp drift*:** Ett råkat klick på *Skarp drift* byter inte längre läge direkt — kräver nu uttrycklig bekräftelse först.
- **Tydligare `kr/kWh` under Elpris nu** samt **hopfällbar VV-AI 168h veckograf** så de 7 dagkorten (Måndag–Söndag) står rent i fokus.

## 1.3.2 (2026-12-04) — Säkerhets- & kodgranskningsfixar
- **Trading upptäcker nu även tidiga pristoppar:** En morgontopp före en billigare eftermiddagstimme klassas nu korrekt som `EXPENSIVE` / `VERY_EXPENSIVE` även när ingen billigare timme kom före den.
- **Utjämnad innetemp & skrivintervall för GM-broms/stopp:** `dm_brake` och `dm_reset` använder nu samma 15-minuters glidande medelvärde som inomhusregleringen och respekterar `min_write_interval_min`.
- **S2–S4 skyddas likadant som S1:** `min/max_total_offset`, `max_offset_change_per_write` och Effektvaktens kurvsänkning gäller nu konsekvent för samtliga klimatsystem `S1–S4`.
- **Register-whitelist & Failsafe vid fabriksåterställning:** `SafetyValidator.is_register_whitelisted()` kontrolleras vid varje skrivning i `ha_client.py`, och `POST /api/config/reset` återställer nu pannan via failsafe om *Skarp drift* var aktivt.
- **Maskerad Tibber-token & Ingress-skydd:** `tibber_api_token` maskeras (`••••••••`) i alla API-svar (bevaras säkert vid sparning), och i Home Assistant Supervisor-läge tillåts endast anrop via Home Assistant Ingress (`403 Forbidden` för direkt extern åtkomst).

## 1.3.1 (2026-12-04)
- **Valbara prismodeller under *Elpris*:**
  - **Smart Trading-algoritm** (relativt dygnspris – standard)
  - **Egna fasta prisgränser (`kr/kWh`):** Ställ själv in vad du tycker är *Mycket billigt*, *Billigt*, *Dyrt* och *Mycket dyrt*!
  - **Kombinerad (Hybrid):** Kör Trading-algoritmen men låter dina egna fasta `kr/kWh`-gränser alltid slå igenom vid extremt låga eller höga priser.

## 1.3.0 (2026-12-04) — Etapp 1 (P0: Säkerhetsmotor, Verklig Start-GM & Intelligent Kompressorrådgivare)
- **Central säkerhetsmotor (`safety_validator.py`) & Single-writer-skydd:**
  - Alla skrivningar mot Home Assistant passerar nu central server-side validering (driftläge, register-whitelist, **Single-writer-skydd** mot t.ex. NibePi, max kurvförändring per skrivning, larmblockering `45001`, föråldrad utegivare och skrivintervall).
  - Ny strukturerad **Simuleringsjämförelse** (`simulation_comparison`) som loggar pumpens/NibePi:s faktiska kurvförskjutning bredvid NibePilots förslag i *Simuleringsläge*.
- **Intelligent kompressorrådgivare & verklig Start-GM (`47206`):**
  - `history_store.py` rekonstruerar nu verkliga kompressorcykler (ON→OFF), separerar **värmestarter** från **varmvattenstarter**, beräknar **median-/snittgångtid**, räknar verkliga korta körningar (`< 10 min`) samt beräknar **värmedrift-exklusivt median-ΔT** (exkluderar varmvattenproduktion).
  - Ny entitet **`Start kompressor GM (47206)`** (`dm_start_heating`) — rådgivaren använder nu pumpens verkliga start-GM (t.ex. `-90 GM`) och föreslår aldrig generiska ändringar om registret saknas.
- **Säkrare gradminutshantering & datakvalitetsfilter:**
  - `dm_brake` och `dm_reset` (`+100 GM`) blockeras nu alltid under varmvattenprioritet.
  - Automatisk filtrering av Nibes felvärde **`-3276.8`** och orimliga temperaturer (`< -50 °C` / `> 110 °C`).

## 1.2.1 (2026-12-02)
- **Fix för On/Off-drifthistorik & Beräknad kostnad/besparing:**
  - `history_store.py` och `advisor.py` känner nu igen NibeGW:s `HEAT` / `HOT WATER`-prioritet även för On/Off-pumpar utan Hz-givare (t.ex. F1245) och använder rätt fältnamn för 24h-statistiken.
  - Beräknad driftkostnad och temperaturskala tar nu direkt hänsyn till vald **Energiklass** och **Uppvärmd yta (`m²`)** innan full 24h-historik samlats in.

## 1.2.0 (2026-12-02)
- **Ny flik: `✨ Rådgivare & Besparing` (lättviktig Nibe-optimeringsmotor, 0 externa beroenden):**
  - **Oberoende Husprofil:** Ange **Energiklass (`A–G`)**, **Stomme / Värmetröghet** (*Tung / Normal / Lätt*), **Antal våningar (`1–3 plan`)**, **Radiatortyp / Golvvärme**, **Uppvärmd yta (`m²`)** och **Kompressoreffekt (`kW`)** – helt frikopplat från husets byggår (t.ex. renoverat 1956-hus i Energiklass B!).
  - **Anläggningshälsa (`0–100`) & 7 komprimerade Nibe-råd:** Analyserar kompressorstarter/dygn, GP1 viloläge anpassat efter antal plan (meny 5.1.11), VB ΔT, KB ΔT/GP2, värmekurva mot Nibes manual, stomme vs elprishorisont, våningsbalans (med 2 valfria extra rumsgivare) och elpatron.
  - **Förbrukning, Redan Sparat & Sparpotential:** Visar beräknad `kWh/m²/år` mot din energiklass, hur många % och `kr/mån` NibePilot redan sparat via elprisstyrning samt uppskattad sparpotential i `kr/år`.
  - **Interaktiv "Vad kostar 1 grad?"-skala (`18,0–24,0 °C`):** Tabell + live-slider som visar exakt effekt i `%`, `kWh/mån`, `kr/mån` och `kr/år` för ditt eget hus.

## 1.1.0 (2026-12-02)
- **Direkt Tibber API-stöd (valfri token under *Elpris*):** Hämtar dagens och morgondagens exakta totalpriser direkt från Tibber GraphQL API (`https://api.tibber.com/v1-beta/gql`) utan krav på separat HA-sensor.
- **Elnätstariff (Höglast / Låglast):** Lägg in elnätsbolagets extra höglastavgift (`kr/kWh`, t.ex. vardagar `06–22`) så både värmeoptimering och VV-AI räknar på riktiga totalpriset inkl. elnät.
- **⚡ Effektvakt / Effekttariff-skydd (Tibber Pulse, HomeWizard P1, Shelly 3EM m.fl.):**
  - Ny valfri entitet *Effektmätare hus* (konverterar automatiskt `W` ↔ `kW`).
  - När husets förbrukning når ditt inställda effekttak (`kW`) under valda timmar spärras kurvhöjningar, kurvan sänks tillfälligt och varmvattenladdning pausas tills effekttoppen passerat (allt avstängt som standard).

## 1.0.8 (2026-12-02)
- **Fysikaliskt exakt flödesvisning i schemat:**
  - **Aktiv värme / varmvatten:** Röd/orange flödeslinje ut och blå retur.
  - **Viloläge med cirkulation (t.ex. `GP1 = 40 %`, kompressor AV):** Blå animerad cirkulationslinje genom den aktiva slingan och blå GP1-ikon så man ser att vattnet cirkulerar utan värmeproduktion.
  - **Helt stilla (`GP1 = 0 %` / `GP2 = 0 %`):** Inga animerade linjer alls – helt nedtonade rör.

## 1.0.7 (2026-12-02)
- **Failsafe vid Paus / Simulering / Omstart (`SIGTERM`):** Återställer automatiskt pannan till din grundkurva (`Heat Offset`), normalt varmvatten (`47041` → `Normal`), oblockerad VV-period (`47134` → `20 min`) och värme PÅ (`47371` → `ON`) när du lämnar *Skarp drift* eller när tillägget/HA stängs ner kontrollerat.
- **Watchdog för frysta givare (`last_updated`):** Upptäcker givare som slutat uppdatera (> 2,5 h, t.ex. tomt Zigbee-batteri), nollställer inomhuskompenseringen säkert till `0.0` och varnar i *Diagnostik & Logg*.
- **Säkerhetspaus vid Nibe-larm (`45001`):** Pausar automatiskt kurv- och GM-skrivningar så länge pannan rapporterar aktivt larm.
- **15-minuters glidande medelvärde på innegivare:** Filtrerar bort korta kallras (t.ex. öppen ytterdörr) och minskar onödiga kompressorstarter på On/Off-värmepumpar.
- **Skarpare hysteres (`0.55` + direkt återgång till grundkurva):** Förhindrar att kurvan hänger kvar på `±1` när smart styrning återgår till `0.0`.
- **Skydd mot utgångna elpriser:** Återgår automatiskt till neutral `0.0` om elprissensorn inte fått aktuella priser.

## 1.0.6 (2026-12-02)
- **Fullbredds-flödesschema på Översikt:** Realtidsflödet får nu 100 % bredd som huvudkort (nästan dubbelt så stort i Home Assistant Ingress) med en horisontell Bento-rad för *Nyckelvärden & 24h drift* direkt under.

## 1.0.5 (2026-12-02)
- **Förbättrad mobilläslighet:** Större typsnitt i flödesschemat samt fullstor horisontell svepning (`680 px`) på mobilskärmar.
- **Tydligare Varmvatten-knapp:** Tog bort dubbletten i nyckelvärdeskortet och gjorde snabbknappen *Starta Extra Varmvatten (3h Tillfällig Lyx)* till en tydlig tryckknapp med `▶ Starta`.

## 1.0.4 (2026-12-01)
- **Nibe Larm-övervakning (`45001`):** Auto-discovery för `sensor.alarm_45001`, röd varningsbanner högst upp över alla flikar vid aktivt larm samt kritisk larmlogg i *Diagnostik & Logg*.

## 1.0.3 (2026-12-01)
- **NibeGW-manual i Dokumentation:** Komplett tabell med exakta visningsnamn och `entity_id` för *Nibe Heat Pump*-integrationen i Home Assistant.
- **Smartare auto-discovery:** Ersätter automatiskt saknade/ogiltiga entitetsfält och matchar `number.period_hw_47134`.

## 1.0.2 (2026-12-01)
- **s6-overlay Supervisor-fix:** Laddar `SUPERVISOR_TOKEN` och `TZ` från `/run/s6/container_environment/` så tillägget alltid ansluter direkt till Home Assistant Supervisor API.

## 1.0.1 (2026-12-01)
- **NibeGW / F1245-registergranskning:** Fixade auto-discovery för `BT1` Utetemperatur (`40004`, exkl. medel `40067`), `BT10`/`BT11` Köldbärare (`40015`/`40016`, tog bort felaktig `40017`) samt rättade *Allow Heating* till register `47371`.

## 1.0.0 (2026-12-01)
- Första publika utgåvan av **NibePilot** för Home Assistant (Bergvärme, Frånluft & Luft/Vatten, 1–4 klimatsystem, Elprisstyrning, VV-AI 168h, Väderprognos, Inomhusreglering, Sommar-/Bortaläge, Virtuell RMU-40 & Simuleringsläge).
