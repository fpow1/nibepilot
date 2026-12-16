# Changelog – NibePilot

## 1.9.37 (2026-12-16) — Hårdvaru-stegskydd + hysteres, höjt & synligt dygnstak (24 K), mjuk vindramp & tydlig givardiagnos

- **Stoppar halvgrads ping-pong när pumpentiteten bara tar heltal (`ha_telemetry.py`, `controller.py`, `ctl_diagnostics.py`):** Läser av `step`-attributet på `curve_offset_s1..s4` så att effektiv stegstorlek aldrig blir finare än pumpens verkliga register (t.ex. `1,0 K` på S735 även om `0,5 K` valts i UI). Dessutom gäller hysteresbandet (`0,55 × steg`) nu även för äkta `0,5 K`-entiteter i både `S1` och `S2–S4`, så svängningar på några hundradelar aldrig skickar upprepade `+2,5 → +2,0 → +3,0 K`-skrivningar.
- **Höjt och konfigurerbart dygnstak (`24 K` standard, lika för F- och lokal S-serie) + beslutsloggning (`config_store.py`, `ha_client.py`, `main.py`, `forms.js`, `i18n.js`):** Tar bort S-seriens extra `12 K / 36 skrivningar`-begränsning (S-serie Modbus TCP och F-serie delar nu standardtaket `24 K` / `48` skrivningar, valbart upp till `64 K` direkt under *Säkerhet*; endast moln-betan `myUplink` behåller `6 K` / `12` skrivningar p.g.a. API-gränser). Dygnstaket nollställs vid midnatt i vald tidszon (`local_dt`) och loggas nu tydligt (utan spam) i **Beslutslogg i realtid** när det eller en extern-ändring-paus slår in.
- **Mjuk vindramp i väderkompensationen (`controller.py`, `explain.py`):** Vindens köldeffekt rampas nu linjärt över `4 m/s` ovanför `wind_threshold_ms` i stället för att göra ett abrupt `±1,7 K`-hopp vid exakt `5,0 m/s`, och förklaringstexten redovisar även vindstyrkan när vindkomponenten bidrar.
- **Skiljer på `unavailable`/saknad utegivare och föråldrad utegivare (`ha_telemetry.py`, `safety_validator.py`, `main.py`):** Säkerhetsmotorns spärr och beslutslogg anger nu tydligt om utegivaren saknas/är otillgänglig (`saknas eller ogiltig: unavailable`) jämfört med att den faktiskt inte rapporterat på >150 minuter (`är föråldrad: XX min`).
- **Dokumentation & tester:** Uppdaterar `docs/manual.md`, anpassar `tests/test_fix_1917_s_beta.py` och lägger till regressionstester i `tests/test_fix_1937_step_cap_wind.py`.

## 1.9.36 (2026-12-15) — Skydd för trådbunden utegivare, ärlig status vid blockerad skrivning, VV-Lyx-spärr mot Larm 163 & städning av GM-reglage

- **Trådbunden utegivare (BT1) & Nibe-rumsgivare (`BT50`/`RMU`) fryser inte längre styrningen när pumpen lever (`ha_telemetry.py`):** Om `outdoor_temp` (eller en trådbunden `BT50`/`RMU`-rumsgivare) har ett giltigt numeriskt värde som står helt stilla i mer än `150 min` utan ny `last_reported`, samtidigt som övrig trådbunden telemetri från värmepumpen (`BT2`, `BT3`, `DM`, `BT7`/`BT6`, kompressor m.m.) uppdateras färskt, flaggas givaren inte längre som fryst. Verkligt döda batterigivare i rum eller tappad pumpanslutning (`unavailable`/`unknown`/alla pumpgivare gamla) fortsätter alltid att utlösa skyddet.
- **Ärlig kurvjustering & tydlig spärrindikator när skrivningar blockeras (`explain.py`, `main.py`, `history_store.py`, `app.js`):** När `SafetyValidator` blockerar skrivning (t.ex. vid larm eller fryst givare) visar översikten och historiken nu pumpens **verkliga** uppmätta kurvjustering (t.ex. `+1,0 K`) tillsammans med `⛔ Skrivning blockerad` och önskat värde (`önskat: +4,0 K`), i stället för att felaktigt visa önskat värde som aktivt i pumpen.
- **Stoppar onödig `Lyx`-laddning som kan ge högtemp-larm 163 (`ctl_hotwater.py`):** Under VV-AI:s insamling/oinlärd-fallback begränsas prisstyrningen nu till högst **Normal** (aldrig **Lyx**), och i strategin **Elprisnivåer** hoppas **Lyx** över automatiskt (`→ Normal`) när varmvattentempen (`BT7`) redan ligger på eller över normalstopp (`stop_temp_normal_c`).
- **Tar bort döda GM-skrivreglage från gränssnittet (`forms.js`, `app.js`, fixar #51):** Tar bort de tre reglagen för gradminutsskrivning (`dm_brake_enabled`, `dm_reset_enabled`, `fast_start_dm_enabled`) och skrivfältet `degree_minutes_write` ur UI:t eftersom gradminuter aldrig skrivs sedan `1.9.15` (full bakåtkompatibilitet för befintlig `config.json` behålls).
- **Dokumentation & tester:** Uppdaterar `docs/moduler.md` och `docs/manual.md` samt lägger till regressionstester i `tests/test_fix_1936_core_safeguards.py`.

## 1.9.35 (2026-12-14) — Tydligare VV-AI-etiketter & texter för 1/2-veckorscykel och 1h-laddning

- **Uppdaterar VV-AI-etiketter, beskrivningar och hjälpbrickor (`i18n.js`, `forms.js`, `app.js`, `index.html`):**
  - Tar bort hårdkodade hänvisningar till `168h` och *"de 2 billigaste timmarna"* så rubriker, strategietiketten på statuskortet (`Strategi: VV-AI (168 h)` / `(336 h)`) och hjälptexter stämmer för både 1-veckors-, 2-veckors- och 1h-laddningsläge.
  - Kortar ner 2-veckorsvalet i rullgardinen (`2 veckor (336 h) – udda & jämn vecka`) så texten inte klipps i mobila/smala fält och lägger till en `?`-hjälpknapp samt förklarande undertext direkt under *VV-AI Inlärningscykel*.

## 1.9.34 (2026-12-14) — VV-AI: stäng Period HW vid uppnådd måltemp, 1h standardladdning, 2-veckorscykel (udda/jämn) och parallell elprisstyrning under inlärning

- **Stänger `Period HW → 0` direkt när VV-AI nått måltemperaturen (`vv_ai.py`):** Tidigare stängdes bara *Tillfällig lyx* när `BT7` nådde planens måltemp, medan `Period HW = 20 min` låg kvar resten av fönstret och fick värmepumpen att ladda vidare mot övre stopptemp och starta korta efterladdningar utan vattenuttag. Nu pausas varmvattnet direkt och stängningen sparas över omstart.
- **Slutar trigga *Tillfällig lyx* vid vanlig VV-AI-laddning & väljer `ONE TIME INCREASE` (`ctl_hotwater.py`, `ha_writes.py`):** VV-AI använder *Tillfällig lyx* enbart när planen verkligen begär **Lyx** (samt vid Duschvakt Auto-Lyx och manuell boost) — komfortgolv, *Ekonomi* och *Normal* öppnar bara `Period HW` i rätt läge. Dessutom prioriteras `"ONE TIME INCREASE"` framför `"3H"` i `ha_writes.py` vid engångshöjning på F-serien.
- **`1 h` laddlängd som ny standard + fixad 1h-selektion (`config_store.py`, `vv_ai.py`):** Planerad uppvärmningslängd ändras från `2 h` till `1 h` och buggen där `1 h` ändå markerade två timmar rättas, så bara den enskilt billigaste timmen före varje duschtopp öppnas.
- **Valbar 2-veckorscykel för udda & jämn vecka (`336 h`) + tvingande inlärningsspärr (`vv_ai.py`, `forms.js`, `app.js`, `diagnostics_view.js`, `i18n.js`):**
  - Nytt val under *Varmvatten* (`hotwater.vv_ai_cycle_weeks`): **1 vecka (168 h)** eller **2 veckor (336 h, udda & jämn ISO-vecka)** för hushåll med olika vanor varannan vecka (t.ex. skiftarbete, hemmajobb eller barn varannan vecka) utan att lugna veckor raderar eller triggar den aktiva veckans laddningar.
  - Alltid hel inlärningscykel före övertagande: spårar verkligt observerade timmar (`168 h` respektive `336 h`) och kör alltid elprisstyrning/Normalläge som trygg fallback i både realtid och 36h-schema tills cykeln är komplett, varefter VV-AI automatiskt tar över.
  - Parallell bakgrundsinlärning när strategin **Elprisnivåer** är vald: `vv_ai_learning_enabled` och `vv_ai_cycle_weeks` visas nu även under *Elprisnivåer* så VV-AI kan samla data i bakgrunden medan 5-stegs prisnivåerna styr.
  - Diagnostikbrickan och VV-AI-kortet visar nu verklig observerad inlärningsprogress (`X / 168 h` eller `X / 336 h`) och aktiv jämn/udda vecka.
- **Tester & dokumentation:** Uppdaterar `docs/moduler.md` och `docs/manual.md`, uppdaterar relevanta integrations-/replay-tester samt lägger till regressionstester i `tests/test_fix_1934_vv_ai_improvements.py`.

## 1.9.33 (2026-12-14) — Fix för fryst givare (last_reported), tydligare failsafe-logg, S1256 register 40063 och F370 myUplink

- **Fryst/föråldrad givare läser `last_reported` (`ha_telemetry.py`):** Kontrollerar nu senaste giltiga tidsstämpel bland HA:s `last_reported`, `last_updated` och `last_changed`. När en ute- eller rumsgivare står helt stilla i flera timmar uppdaterar HA `last_reported` utan att ändra `last_updated` — tidigare flaggade NibePilot det felaktigt som en fryst givare efter 150 minuter och återgick till `0,0`.
- **Tydligare loggning i Diagnostik (`main.py`):**
  - Failsafe-återställning av pumpen vid omstart/uppdatering eller lägesbyte loggar nu alltid exakt vilka värden som återställdes i *Beslutslogg i realtid* (så återställningar tillbaka till grundläge/backup aldrig sker tyst).
  - Om en verkligt föråldrad/saknad givare blockerar skrivning loggas det tydligt en gång (utan loggspam varje minut).
- **S1256 / Modbus TCP register `40063` (`entity_specs.py`, `ha_common.py`, `entity_picker.js`, `docs/modellmatris.md`):** Bekräftar och lägger till `40063` (`number.stop_temperature_hw_high_temperature_40063`) för `hw_stop_lux` i S-serien (Modbus TCP), inklusive auto-upptäckt, samt delar upp felmeddelandet för overifierade register så de inte längre felaktigt benämns som F-serie/NibeGW.
- **F370 via myUplink (`entity_specs.py`, `main.py`):** Godkänner entitet med `_offset` för `curve_offset_s1`..`s4` när live-attributen från HA bekräftar exakt `-10..+10` och steg `1` (och namnet inte gäller kylning, kalibrering, rumsgivare eller varmvatten), samt rensar uppstartsvarningen när live-status bekräftats.
- **Tester:** Nya regressionstester för samtliga fyra rättningar i `tests/test_fix_1933_user_reports.py`.

## 1.9.32 (2026-12-13) — Valbart vädrings- & chockfallsskydd för inomhusgivare

- **Vädrings- & chockfallsskydd (av som standard, aktiveras under *Inomhusreglering*):**
  - Upptäcker plötsliga lokala temperaturfall inom 30 minuter (standard `0,6 °C`, valbart `0,3–2,0 °C`) — exempelvis öppet vädringsfönster, altandörr eller lokal kyla vid givaren — och fryser tillfälligt en referenstemperatur från före fallet (högst upp till måltemperaturen) under upp till vald hålltid (standard `45 min`, valbart `15–120 min`).
  - Skyddar både inomhusregleringen och elpatronvaktens innesänkningsspärr (`heater_guard_indoor_drop_c`) så elementen inte värms skållheta i onödan, medan den verkliga mätta temperaturen alltid visas i gränssnittet.
  - Alltid fail-safe: släpper direkt när rummet återhämtar sig inom `0,2 °C` från fryst nivå, vid nödsäkerhet (`≥ 3,0 °C` under mål eller `≤ 10,0 °C`), eller när max hålltid löper ut (utan att trigga om i loop). Enstaka spikhopp uppåt och avkylning över måltemp (t.ex. utvädrad kaminvärme) filtreras bort.
- **Gränssnitt & förklaringar:** Snygg utfällbar inställningsbox direkt under *Inomhusreglering*, live-statusbricka (*Redo* / *Aktivt*) i `indoorLiveStrip`, hjälptext i `?`-guiden samt klartext i `explain_cycle()` och beslutsloggen.
- **Dokumentation & tester:** Uppdaterar `docs/moduler.md`, `docs/manual.md` och `README.md`, samt lägger till omfattande regressionstester i `tests/test_fix_1932_draft_guard.py`.

## 1.9.31 (2026-12-13) — S-serie EEV-kalibrering (kod 561) hanteras som driftinformation

- **S-serie EEV-kalibrering (kod `561`) blockerar inte längre styrningen:** Lägger till NIBE S1156/S1256:s periodiska kalibrering av den elektroniska expansionsventilen (`561` i `INFO_ALARM_CODES` i `ha_common.py`) som neutral driftinformation i stället för ett aktivt larm på register `31976`. Om pumpen rapporterar ett verkligt klass 1-larm (`alarm_class1`) fortsätter det alltid att blockera styrningen.
- **Tester:** Utökar `tests/test_fix_1922_alarm_model.py` med regressionstester för kod `561` (både som normal driftinfo och med aktivt klass 1-larm).

## 1.9.30 (2026-12-13) — Höjt dygnstak i S-betan, synlig version i översikten och tydligare rådgivartexter

- **Höjt dygnstak i S-seriens Modbus TCP-beta (`12 K` / `36` skrivningar per dygn):** Efter bekräftad stabil drift på riktiga S-pumpar höjs S-betans dygnstak från `6 K / 24` till `12 K / 36` (fortsatt max `1,0 K` per skrivning och återläsningskontroll efter varje skrivning; myUplink-molnbetan behåller sitt snävare molntak).
- **Synlig version i sidomenyn & översikten:** Aktuellt versionsnummer (`v1.9.30`) visas nu direkt i sidohuvudet på alla flikar (utöver *Diagnostik & Logg* och diagnostikfilen).
- **Tydligare texter på rådgivarkorten:** Förtydligar att "avstängda funktioner" gäller NibePilots egna moduler (och går att testa riskfritt i *Simuleringsläge*), samt att besparingssiffrorna är schablonuppskattningar mot fast värmekurva utan elprisstyrning.

## 1.9.29 (2026-12-13) — VV-AI sparas nu permanent i /data och fångar duschar vid snabb varmvattenstart

- **VV-AI sparas nu permanent i `/data` mellan omstarter och uppdateringar:** `NibePilotApp()` skickar nu `ConfigStore`:s verkliga datakatalog (`NIBEPILOT_DATA_DIR`, i produktion `/data`) vidare till både `HistoryStore` och `ControlEngine`/`VvAiEngine`, och `ControlEngine(data_dir=None)` respekterar `NIBEPILOT_DATA_DIR` när variabeln är satt. Tidigare skapades en ny tillfällig `/tmp`-mapp vid varje add-on-start, vilket gjorde att inlärda VV-AI-profiler nollställdes vid uppdatering och omstart.
- **Full duschmätning när `HOT WATER` slår in mitt under dusch:** Om ett verkligt tapp redan börjat på `BT6` under värme-/vilodrift fortsätter `observe_bt6()` att följa nedgången tills `BT6` vänder uppåt (+0,5 °C) eller tappar av, även om växelventilen slår över till varmvattenladdning direkt under duschen. Rena laddstarter utan föregående tapp ignoreras fortsatt som tidigare.
- **Tester:** Nya regressionstester i `tests/test_fix_1929_vv_ai_persistence.py` (inkl. fullt produktionsomstartstest med `NibePilotApp(data_dir=None)` och uppspelning av verklig dusch över `HOT WATER`-omslag).

## 1.9.28 (2026-12-13) — Smartare Elpatronvakt, tydligare förklaringar och versionsvisning

- **Smartare Elpatronvakt (Nivå 1, fail-safe):**
  - Spärrar alltid pris- och väderhöjningar nära elpatronen oavsett utetemperatur (tar bort `-10 °C`-undantaget för prishöjning).
  - Dämpar prishöjningar stegvis vid sträng kyla under `heater_guard_no_drop_below_c` även innan gradminuterna nått tillsatsgränsen.
  - Ny inställning **Tillåten innesänkning under måltemp (°C)** (`safety.heater_guard_indoor_drop_c`, standard `1,0 °C`): håller tillbaka små innetemp-höjningar nära elpatronstarten tills innetempen faktiskt fallit under den tillåtna gränsen.
  - Sänker standardvärdet för reservgränsen `allow_heater_below_outdoor_c` från `-10 °C` till `-20 °C` (används bara när inomhusstyrning är avstängd eller innegivare saknas), samt markerar `heater_guard_active` tydligt när elpatronen faktiskt går.
- **Tydligare förklaringar & snabbgenväg i gränssnittet:** `explain_cycle()` tar nu med elpatronvaktens, effektvaktens eller larmpausens orsak i klartext; *Elpris*-fliken har en klickbar *Elpatronvakt*-bricka som hoppar direkt till inställningen under *Värmekurva & Gränser*, och *Elpatronvakt*-kortet visar status och gränser live.
- **Rensar pausvarning vid sparning:** `clear_write_backoff()` rensar nu även `foreign_changes` när användaren sparar inställningar, så den gula pausvarningen försvinner direkt.
- **Riktig add-on-version (`app_version`):** Läses ur `config.yaml` (inkl. `COPY config.yaml /app/config.yaml` i `Dockerfile`), skickas i `/api/health`, `/api/bootstrap`, `/api/state` och diagnostikfilen samt visas under *Diagnostik & Logg*.
- **Tester:** Nya regressionstester i `tests/test_fix_1928_heater_guard.py`.

## 1.9.27 (2026-12-13) — Rätt hemkoordinater för väderprognos, synlig väderkälla och samstämd prognostemperatur

- **Automatisk synk av Home Assistants hemkoordinater:** Vid uppstart hämtas `latitude` och `longitude` från HA `/config` även när startguiden redan är klar om inställningen fortfarande stod kvar på Stockholms standardvärde (`59.3293, 18.0686`). Egna inmatade koordinater rörs aldrig.
- **Rätt väderkälla, tidszon och enhet:** `source: "auto"` använder mappad HA-väderentitet (inkl. `weather.get_forecasts`) om koordinaterna fortfarande är orörda Stockholms-default; `source: "ha_entity"` kan aldrig längre få tillbaka gammal Open-Meteo-cache; naiva tidsstämplar från HA tolkas i lokal tidszon; `°F` konverteras till `°C`; Open-Meteo hämtar `3` dygn (`forecast_days=3`); och demoprognosen startar på aktuell utetemperatur.
- **Samstämd prognos & synlig väderkälla:** KPI-rutan *Prognos (+6h)* och förklaringstexten visar samma faktiska prognostemperatur som vädergrafen (styrningens `forecast_adjust`-kalibrering är oförändrad), och en ny bricka *Väderkälla* visar om prognosen kommer från HA-entitet, Open-Meteo (med koordinater) eller Demo.
- **Tester:** 8 nya regressionstester (`tests/test_fix_1927_weather_location.py`, totalt 290 tester).

## 1.9.26 (2026-12-13) — Säkrare historik, kompressorhälsa, tätade skrivskydd och graf-/loggfixar

- **Långtidshistoriken skyddas vid 7-dagarsrensning:** avslutade dygn i `daily_summary` skrivs inte längre över med delvis rensade 1-minutsrader, och dygn med `0 kWh` + elprisdata sparas som `0,0 kr` (så kostnadsstatusen blir fullständig).
- **Kompressorhälsa läses nu in från Home Assistant:** de sex kompressorentiteterna från 1.9.22 (starter, drifttimmar, VV-timmar, BT14 hetgas inkl. över 110 °C, BT17 suggas och BT12 kondensor ut) hamnar nu i telemetrin och historiken.
- **Tätade skrivskydd och bättre samspel:** lägesbyten och återställningar serialiseras mot bakgrundscykeln (`_eval_lock`), verifieringstimern efter skrivning nollställs inte av upprepade skrivningar, avsiktliga pauser (manuell ändring på pumpen / verifieringspaus) ger inte längre falska skrivfelloggar, SPA- och dygnstaksblockeringar syns kvar i felmeddelandet, S-beta och myUplink-beta tvingar alltid max `1,0 K` per skrivning, direktändring av kurvjustering går via samma skydd, extern bortalägesbrytare kan inte dra ner grundförskjutningen, och återställning av *Tillåt värme* klarmarkeras inte när entiteten är `unavailable`.
- **Kurvrådgivare & entitetsupptäckt:** rådgivaren filtrerar bort riktiga HA-varmvattenlägen (`Hot water`, `Varmvatten`, `20`, `cooling`) och skriver tydligt när utetemperaturen varierat mindre än 5 °C. Upptäckten avvisar nu *starta manuell avfrostning* från `defrosting`, veckoscheman (*fredag* m.fl.) från `hotwater_demand_mode` och `40940` från S-seriens Modbus TCP-gradminuter (#35).
- **Grafer & gränssnitt:** tog bort höjdtransitionen som kunde göra grafer suddiga och hårkorset snett, lade till `safety`/`manual` under *System* och `heater` under *Styrning* i loggfiltren, fixade färger i långtidshistorikens förklaring, visade fasta elprisreglage direkt vid val av `pricing_mode`, fixade negativa elprisstaplar, mobiltryck (`onpointerdown`) och rensning av peklyssnare på tomma grafer.
- **Tester:** 13 nya regressionstester (`tests/test_fix_1926_safety_and_history.py`, totalt 282 tester).

## 1.9.25 (2026-12-12) — Kurvråd från dina mätdata och renare grafer

- **Kurvrådet bygger på hur ditt hus beter sig, inte på en tabell.** Den gamla tumregeln ("kurva 6–7") kunde säga emot en kurva som fungerar bra, och "kurva 8 ligger inom 6–7" var ett fel. Nu tittar rådgivaren på de senaste 7 dygnens värmetimmar med innegivare: hur mycket extra NibePilot fick justera, och om det behovet växer när det blir kallare.
  - Litet behov: *Värmekurva X passar huset*.
  - Lika stort behov oavsett väder: höj eller sänk grundförskjutningen ett steg.
  - Behovet växer med kylan: höj eller sänk kurvan ett steg.
  - Det följer NIBE:s regel (förskjutning när det är fel oavsett väder, lutning när det följer utetemperaturen, ett steg i taget, vänta ett dygn). Utan innegivare eller med mindre än 5 dygns data ges inget kurvråd. NibePilot ändrar aldrig kurvan själv.
- **Inga GP1-råd när pumpen sköter GP1 i Auto.** GP1-kortet och raden "GP1 viloläge 25–35 %" är borta. ΔT på värmebäraren visas bara när det är högt (smutsfilter, stängda ventiler), med hänvisning till NIBE:s meny 5.1.14. Köldbärarens gränser följer NIBE (2–5 K).
- **Alla grafer har nytt utseende:** en tidsaxel, olika enheter i egna rutor under varandra (inga dubbla y-axlar), fasta färger (fram orange, retur blå, börvärde grå streckad, kurvjustering lila, ute grön-blå) och senaste värdet vid linjens slut. Ett hårkors går genom alla rutor och visar alla värden vid den tiden.
  - *Drifthistorik:* temperaturer överst, kurvjustering och ute under. Gradminuter kan slås på. Billiga/dyra timmar som bakgrund och en röd remsa när elpatronen gick. Elpatronstapeln ovanför visas bara om elpatronen gått.
  - *Inne:* innetemperatur mot målet på en tät skala, kurvjustering under.
  - *Väder:* prognos, vind med egen skala, och väderjustering bara när modulen är på.
  - *Elpris:* prisstaplar (grön billig, grå normal, röd pristopp) och planerad kurvjustering i egen ruta.
  - *Varmvatten:* veckografen visar inlärd förbrukning och planerad laddning med de valda billiga timmarna i grönt.
  - *Långtidshistorik:* dygnsmedel för köldbärare och ute överst, drifttimmar per dygn under.
  - *Värmekurva:* min/max framledning visas som linjer, "Sommarstopp" heter "Värmestopp", och den aktiva kurvan visas bara när den skiljer sig från grundkurvan.

## 1.9.24 (2026-12-12) — Rätt väg till styrning: myUplink eller Modbus TCP

- **NibePilot kollar själv om myUplink kan styra din pump.** Väljer du **myUplink** under *System & entiteter* letar NibePilot i Home Assistant efter reglaget *Heating offset climate system 1* (punkt `3671` på S-serien, `47011` på F-serien). Home Assistant gör det till ett reglage bara när myUplink tillåter ändringar, vilket beror på modell, tillverkare och ibland abonnemang. Kollen läser bara och ändrar inget.
  - **Finns reglaget:** ett klick (efter varningen) kopplar det och slår på myUplink-betan.
  - **Finns det men är avstängt i Home Assistant:** NibePilot säger var du aktiverar det.
  - **Finns det inte:** "Bara övervakning via myUplink", med rekommendationen Modbus TCP (S-serien) eller NibeGW (F-serien) och en länk till guiden.
- **Steg-för-steg-guide för Modbus TCP på S-serien** i [anslutning.md](../docs/anslutning.md#modbus-tcp-s-serie): nätverk (meny 5.2), Modbus TCP (meny 7.5.9), integrationen i Home Assistant, vilka entiteter som ska slås på, valet i NibePilot och S-betan. Länk finns direkt i Modbus TCP-rutan.
- NibePilot ändrar aldrig värmekurva eller min/max framledning via myUplink. Punkterna är kända (`3667`, `3675`, `3679` på S-serien), men att molnet tar emot ändringar är inte bekräftat.

## 1.9.23 (2026-12-12) — Små rättelser, ett steg i taget

- **Rapporten kan stängas av eller komma varje månad.** Under *Diagnostik och logg* väljer du *Av*, *Varje vecka* (måndag kl. 08, som förut) eller *Varje månad* (den 1:a kl. 08, med förra månadens siffror). Hade du stängt av veckorapporten förblir den avstängd.
- **Kurvjusteringen syns i pumpens ruta.** Brickan med pumpens driftläge visar nu också *Kurvjustering S1 nu*, alltså det värde som står i pumpen just nu (47011).
- **Grundförskjutning och värdet i pumpen skiljs åt** på sidan *Värmekurva*. Rutan som hette *Kurvavvikelse / Förskjutning* heter nu *Grundförskjutning S1*: det är NibePilots utgångsläge. Under värdet står vad som är inställt i pumpen just nu, som kan skilja sig medan NibePilot styr (till exempel +1 som grund men 0 i pumpen vid högt elpris).
- **Rådgivaren litar på Nibe när GP1 går i Auto.** Värmebärar-ΔT visas som en observation; ett lågt ΔT ger inte längre rådet att sänka GP1 och drar inte ner hälsopoängen. Ett högt ΔT tipsar om smutsfilter och stängda ventiler.
- **GP1 i viloläge** visas bara som information. NibePilot läser pumpens aktuella fart, inte inställningen i meny 5.1.11, och säger det. En högre vilohastighet kan vara medveten i hus med flera plan, så ingen poäng dras.
- **Ventilationsfliken döljs på bergvärmepumpar utan FLM.** Den visas bara när FLM är vald och någon av dess entiteter (frånluft, avluft eller fläktläge) är kopplad.
- **Varmvatten medan VV-AI lär sig:** en rad som säger att inlärningen pågår, i stället för "Vanlig dusch/uttag: —" på varje dag.
- **Väderprognosen visas även när vädermodulen är av**, så länge prognosen är kopplad. Den påverkar då aldrig kurvan.

## 1.9.22 (2026-12-12) — Larm, meddelanden och avfrostning skiljs åt

- **Kod 221 under avfrostning är inte längre ett larm.** På S-serien sätts larmnumret (31976) till 221 vid varje avfrostning, utan att det syns i pumpens larmlogg. NibePilot visar då "Avfrostning pågår" i en lugn blå rad i stället för ett rött larm, och fortsätter styra.
- **En larmmodell enligt Nibes egen indelning:** riktiga larm (röd lampa, loggas) och informationsmeddelanden (grön/vit lampa, går över av sig själva). Nya valfria entiteter för S-serien via Modbus TCP och myUplink: `Class 1 alarm` (32196, pumpens egen larmflagga) och `Defrosting (EB100-EP14)` (31820). Klass 1-flaggan avgör alltid när den är kopplad.
- Utan avfrostningsentitet räknas 221 som larm först om den ligger kvar i 20 minuter. Kod 183 (avfrostning pågår) och 270 (kompressorn förvärms) är alltid meddelanden. Alla andra koder stoppar skrivningar som förut.
- Tryck *Sök & fyll i automatiskt* under *System & entiteter* och *Spara* för att koppla de nya entiteterna.
- **Tydligt vilken beta som behövs:** NibeGW (F-serien) behöver ingen beta. Modbus TCP (S-serien) behöver S-betan och myUplink (F och S) behöver myUplink-betan, plus Skarp drift. Appen visar bara betan för din anslutning, med en rad som säger exakt detta. Samma tabell i README och manualen.
- **Simulering för alla:** etiketten visar "Simulering" på alla anslutningar, även utan beta. NibePilot loggar då vad den skulle ha gjort.
- **BT16 förångare för frånluftspumpar (#29):** F370, F470, F730, F750 och S735 kan nu koppla `40020` BT16, inte bara luft/vatten.
- **Genomgång av mappningen för varje modell** mot Home Assistants registerfiler (yozik04/nibe 2.27.0) och NIBE:s Modbus-dokument:
  - *Tillåt värme / Sommarläge* kunde kopplas mot `47137` **Driftläge** (Auto/Manuellt/Endast tillsats) i stället för `47371` **Tillåt värme**. Nu bara `47371`. Har du `47137` i det fältet: tryck *Sök & fyll i automatiskt* och *Spara*.
  - Solcells- och EME 20-värden (`42035`, `32177`, `32179`) kopplas inte längre som husets effekt, och pumpens egna prisregister (`41427` m.fl.) inte som elpris.
  - S-serien: *mer varmvatten* kopplas till läget `40698`, inte antal minuter `40226`. Fläktläget är `40105` (ventilationsläge), inte en givare för fläktvarv. BT16 tas från utedelen (`31623`) eller S735 (`31625`), aldrig från frånluftsmodulen S135 (`30363`).
  - S-serien: rättade givaralternativ (BT10/BT11, BT6/BT7 var omkastade) och nya register för beräknad framledning, kompressorfrekvens, tillsatseffekt och GP1/GP2.
  - F2040/F2050/F2120 med VVM eller SMO 40: BT16 från utedelen `44363`.
- **Sommarläget är borttaget, driftläge Auto rekommenderas.** Enligt NIBE:s registerlista verkar *Tillåt värme* (`47371`) bara i driftläge *Manuellt*. I *Auto* (rekommenderat, meny 4.2) stoppar pumpen själv värmen vid stopptemperaturen, så Sommarläget gjorde ingen nytta. En skrivning mindre till pumpen.
  - Brickan där Sommarläget satt visar nu **pumpens driftläge** och ett tips om att byta till Auto om pumpen står i Manuellt.
  - **Ny valfri entitet:** `47137` *Operational mode* (F-serien via NibeGW). **Läses bara, skrivs aldrig.** Tryck *Sök & fyll i automatiskt* och *Spara* för att koppla den.
  - NibePilot stänger aldrig av *Tillåt värme*. Hade du Sommarläget på före uppdateringen slår NibePilot på *Tillåt värme* igen en gång i Skarp drift och skriver det i loggen. Gamla inställningar läses in utan varningar.
- **Min och max framledning S1 har egna rader** under *System & entiteter* (47015/47019 på F-serien). Förut syntes inte vad *Sök & fyll i automatiskt* hittade förrän du sparat.
- **Replay-tester på en riktig vecka från en F1245.** Varje beslut kontrolleras mot säkerhetsgränserna, och hela veckans beslut jämförs med en facitfil så att ändringar i koden inte ändrar styrningen av misstag.
- **Hälsokoll med kompressorloggen (F-serien via NibeGW).** Nya valfria entiteter som bara läses: kompressorstarter (43416), drifttid (43420), drifttid varmvatten (43424), hetgas BT14 (40018), suggas BT17 (40022) och kondensor ut BT12 (40017), på VVM/SMO 44069/44071/44073/44059/44061/44058. Rådgivningen visar starter per dag och minuter per start, med varning vid korta cykler (tumregel: under 20 min per start eller fler än 24 starter per dygn), och högsta hetgas jämfört med veckan innan. Pumpen har eget hetgasskydd, så NibePilot bedömer ingen gräns. Veckorapporten tar med starter, drifttimmar, varmvattenandel och hetgas jämfört med förra veckan.
- **Veckorapport i Home Assistant.** Varje måndag kl. 08 kommer en avisering med förra veckans siffror: temperaturer, drifttimmar, starter, el och kostnad, elpatron, elpris när pumpen gick, köldbärare och NibePilots beslut. Förhandsvisning, av/på och *Skicka nu* under *Diagnostik och logg*. Ändrar inget i pumpen.
- **Rätt anslutning hittas automatiskt för S-pumpar via Modbus TCP.** Nibe-integrationen skapar entiteter som `climate.climate_system_s1`, och de räknades felaktigt som tecken på myUplink. Då blev valet "oklart" och inget kopplades. När inga entiteter alls hittas visar appen nu steg för steg hur du aktiverar de avstängda entiteterna i Home Assistant, och hur många Nibe-entiteter som är avstängda där (läses via Home Assistants entitetsregister, bara läsning).
- **Färre och rätt förslag i "entiteter som kan kopplas"** under *System & entiteter*: bara platser som passar din pump och inställning. Inga förslag om borrhål 2 med ett borrhål, och inga CO₂- eller fuktgivare från huset när pumpen saknar ventilation. Raden med valfria platser är kortare.
- **Rådgivaren kallar sina kurvintervall för tumregel**, inte "Nibes manual", eftersom de inte kommer från NIBE.
- **Genomgång av alla sidor** på mobil, surfplatta och dator, på svenska och engelska:
  - Ingen sida är längre bredare än skärmen på mobil (beslutsloggen sköt ut 5 px).
  - Beslutsloggen visar 24-timmarsklocka, läget i ord ("Simuleringsläge") och inte "[Simulering]" två gånger.
  - Hjälptexter (t.ex. under *Planerad hemkomst*) hade ingen stil och visades i brödtextstorlek. Nu små och grå som övriga.
  - Värmekurvans graf fyller höjden bredvid reglagen i stället för att lämna en tom yta.
  - Pumpprofil och husprofil: valen kapas inte längre, och rutnätet går jämnt ut.
  - Alla entitetsnamn finns på engelska. "Single-writer-skydd" heter "Skydd mot dubbel styrning", "Fläkthastighet Select" heter "Fläktläge".
  - Rådgivarens rubrik och utfällbara tabeller har samma stil som övriga sidor.
  - Elpris-sidan: brickan "Elpris +0,00 K" heter "Kurvjustering från elpris".
  - Långtidshistoriken visade elpatronenergin för hela perioden med etiketten "24h" och en lös klammer. Rättat.
  - Startguiden nämner myUplink-betan under "Jag styr i myUplink".
- **Manualen och README säger vilken anslutning du ska välja** för din pump och visar vilka modeller som är kartlagda, på vilken dokumentation, och vilka som är bekräftade på en riktig pump.

## 1.9.21 (2026-12-12) — Styrning via myUplink som beta

- **Testa styrning via myUplink (beta)** under *System & entiteter*, för F- och S-serien. Avstängd från början, och en tydlig varning visas innan den slås på.
- Bara **kurvjustering S1**, och bara om Home Assistant visar den som ett reglage med intervallet −10 till +10. Vissa pumpar tar emot ändringar via myUplink utan abonnemang, andra kräver Premium.
- Högst 1 K per ändring, 12 ändringar och 6 K per dygn. Varje ändring kontrolleras inom 10 minuter; tar pumpen inte värdet stängs betan av automatiskt och det loggas.
- Är *Smart prisanpassning* på skriver NibePilot ingenting. Ändras kurvjusteringen utanför NibePilot pausar den i 6 timmar (som tidigare).
- Etiketten högst upp visar "NibePilot styr (myUplink-beta)".

## 1.9.20 (2026-12-12) — Inga radbrytningar i värden, tydligare knappar

- **Värden bryts aldrig mitt i:** genomgång av alla sidor på dator, surfplatta och mobil. Tabellerna under *Diagnostik och logg* (dygnshistorik) och *Rådgivare* (innetemp och kostnad) håller varje värde på en rad och rullar i sidled i stället. Varmvattnets toppar per dag ("07:00, 20:00") och knapparna i grafernas förklaring bryts inte heller längre.
- **Gråa knappar för min/max framledning förklarar vad du ska göra:** slå på entiteten i Home Assistant om den är avstängd, tryck *Sök & fyll i automatiskt* under *System & entiteter* och sedan *Spara*. Manualen listar nu `Min Supply System 1` och `Max Supply System 1` bland entiteterna att slå på.
- **"Sparas direkt" gäller knapparna på brickorna** och heter nu "Knapparna sparas direkt". Spara-raden längst ner gäller övriga inställningar och säger det.
- Manualen förklarar prickarna i menyn.

## 1.9.19 (2026-12-12) — Grön prick för Värmekurva och värden på en rad

- **Värmekurva & Läge får grön prick när NibePilot styr** (Skarp drift på en anslutning som skriver, t.ex. NibeGW). Allt NibePilot gör med värmen går via kurvjusteringen, så en grå prick där var missvisande. Väderprognos är fortfarande grå när vädermodulen är avstängd.
- Värden som "13 °C" i brickorna under Värmekurva & Läge bryts inte längre på två rader; är brickan smal hamnar plus/minus under värdet i stället.

## 1.9.18 (2026-12-12) — Ändra pumpens inställningar med bekräftelse

- **Inställningar i pumpen går att ändra från NibePilot igen** (F-serien via NibeGW, i Skarp drift): värmekurva S1–S4, stopp värme, stopp tillsats och nu också min och max framledning S1. Varje ändring visar en bekräftelse ("Ändra Max framledning S1 från 55 till 54 °C?"), loggas på svenska och engelska och kontrolleras mot pumpens värde efter en minut. Sedan 1.9.15 sparade knapparna bara värdet i NibePilot utan att skriva till pumpen; det är rättat.
- Samma skydd som för automatiken: entitetskontroll, rätt register, pumpens egna min/max (avvisas, kläpps aldrig) och högst 3 steg på kurvan eller 10 °C per ändring.
- **Automatiken skriver fortfarande aldrig** dessa inställningar, och gradminuter skrivs aldrig, inte ens manuellt.
- Med myUplink, Modbus TCP eller i Simulering visas värdena bara, med en rad om varför och var man ändrar dem.
- Min och max framledning S1 läses nu från pumpen och visas.

## 1.9.17 (2026-12-12) — Kontroll efter skrivning, tak per dygn och beta-ruta

- **Kontroll efter skrivning:** varje skrivning till pumpen jämförs med Home Assistants verkliga värde vid senare avläsningar. Bekräftade skrivningar loggas. Tar pumpen inte värdet inom 5 minuter loggas det tydligt på svenska och engelska, visas under *Diagnostik och logg*, och skrivningar till just den entiteten pausas i 30 minuter i stället för att göras om i blindo.
- **Borrhålskoll (bergvärme):** rådgivningen jämför köldbäraren in (BT10) de senaste 14 dygnen med samma period i fjol och varnar om den är minst 1,5 °C kallare, med utetemperaturen som jämförelse. Varnar också om köldbäraren gått ner till −5 °C eller lägre. Visas bara när det finns uppmätt data.
- **Ändringar utanför NibePilot:** ändras kurvjusteringen på pumpens display, i myUplink eller av en automation i HA medan NibePilot kör skarpt, loggas det och NibePilot pausar sin egen styrning där i 6 timmar (`safety.foreign_change_pause_hours`, 0 = ingen paus). Två styrningar ska aldrig motarbeta varandra. Spara inställningarna för att återuppta direkt.
- **Vem styr pumpen:** en etikett i toppen visar alltid om NibePilot styr, simulerar, är pausad eller bara övervakar (myUplink och Modbus TCP utan beta).
- **Startguiden frågar "Vem ska styra pumpen?"** med tre tydliga val: NibePilot styr (F-serie via NibeGW), Jag styr i myUplink (NibePilot övervakar), S-serie lokalt (övervakning, styrning som beta).
- **S-beta:** varning vid reglaget att stänga av Smart prisanpassning och värmescheman i pumpen och myUplink först.
- **Tak per dygn:** högst 48 skrivningar per entitet och högst 16 K total kurvändring per dygn (går att ändra under säkerhetsinställningarna). Når NibePilot taket stoppas skrivningen och det loggas. Spegling av RMU-40-temperaturen räknas inte.
- **Beslutsloggen på klarspråk:** varje rad säger vad som ändrades (eller skulle ändras) från vad till vad, varför uppdelat per modul (elpris med pris och snitt, inne med temperatur och mål, väder med prognos, solöverskott), vad varmvattnet gör, och husets läge just då (ute, framledning, gradminuter, varmvatten). Samma text, på svenska eller engelska, visas överst på översikten som "vad händer nu".
- **Vakthund på huset:** är inomhusmodulen på och det blir mer än 1,5 °C kallare än målet sänker NibePilot inte kurvan under grundläget, oavsett elpris, väder eller sol. Loggas när det börjar och när det är över. Bortaläge och sommarläge påverkas inte.
- **S-styrning (beta) via Modbus TCP:** frivillig, avstängd som standard. Bara kurvjustering S1 på register 40031 (entiteten måste bära registernumret), högst 1 K per skrivning, 6 K och 24 skrivningar per dygn. Tar pumpen inte värdet stängs betan av automatiskt och det loggas. myUplink är fortfarande bara övervakning.
- **Diagnostik med ett klick:** *Ladda ner diagnostik* under Diagnostik och logg ger en fil att bifoga i GitHub-ärenden: mappning, entiteternas värden och gränser, telemetri, skrivkontroller och de senaste 100 loggraderna. Tibber-token maskas och positionen avrundas.
- **Beta-ruta:** en ruta första gången efter uppdateringen säger att NibePilot är en beta och att fel ska rapporteras på GitHub. S-serien och myUplink får en extra uppmaning att köra startguiden eller automatisk sökning igen och kontrollera max och min framledning i pumpen. Rutan försvinner när man klickat *Jag förstår*.

## 1.9.16 (2026-12-12) — Tydligare gränssnitt, jämförbar energi och rätt gradminuter på S-serien

- **Gradminuter på S-serien läses bara från `40012`.** Oscars registerexport (VVM S325 / F2050) visar att `40019` är "Begränsning GM", inte gradminuter.
- **Energi och kostnad:** hus och pump räknas från samma dag när båda mätarna finns, så de går att jämföra. Ny knapp **Nollställ från idag** och **Visa all historik**; bara ett startdatum sparas, ingen historik raderas och CSV-exporten innehåller alltid alla dygn. Kostnaden står på en egen rad, fönster som bara upprepar samma siffror döljs, och kortet heter nu *Energi och kostnad*.
- **Elpris:** priskällan visas kort i rutan och förklaringen i en egen rad under.
- **Layout:** rutremsor fördelas jämnt (till exempel 3+3 i stället för 4+2 med tomma platser), och rutan *Det här kan NibePilot göra* ligger i full bredd under fälten.
- **Grafer:** 24-timmarsklocka på både svenska och engelska, tidsetiketterna anpassas efter bredden så de inte överlappar på mobil, och elpatronlinjen ritas bara när elpatronen har gått.

## 1.9.15 (2026-12-12) — Säkerhetsrelease: S-serien och myUplink bara övervakning, inga riskabla skrivningar

Bakgrund: en S735-användare fick *Max framledning S1* satt till 20 °C och värmen stannade. Granskningen hittade fel S-register i 1.9.14 och att skrivningar klämdes till entitetens min/max i stället för att avvisas.

- **Bara F-serien via NibeGW skriver till pumpen.** S-serien (Modbus TCP) och allt via myUplink är bara övervakning tills registren är bekräftade på en riktig pump. Appen visar tydligt vad anslutningen klarar när du väljer den.
- **NibePilot skriver aldrig kurvlutning, stopptemperaturer, min/max framledning eller gradminuter**, varken i styrning, direktändring eller återställning. Optimeringen behöver bara kurvjustering och varmvattenläge. Elpatronvaktens gradminutsskrivning är därmed avstängd.
- **Värden utanför entitetens min/max avvisas och loggas**, de kläms inte längre till gränsen.
- **Max 1 K kurvförändring per skrivning som standard.** 0 betyder inte längre obegränsat.
- **Ny skrivspärr (`physical_write_allowed`):** varje skrivning kräver en verifierad anslutningsprofil, en nyckel som får skrivas för profilen, och om entiteten bär ett registernummer måste det vara det verifierade. Utan konfiguration skrivs ingenting.
- **S-seriens register rättade** mot yozik04/nibe (samma filer som Home Assistant använder): BT2 `30006` (30005 är EP21-BT2), kurva/offset S1 `40027`/`40031` (40026/40030 är klimatsystem 2), VV-behov `40057` (40056 är extern rumsgivarjustering), gradminuter `40012` (40019 är "Begränsning GM" i Oscars VVM S325-export, 40940 är GP12 över Modbus TCP), mer varmvatten `40698`. De gamla suffixen godtas inte längre.
- **Elpris:** Home Assistants inbyggda Nord Pool och Tibber har ingen prislista i sensorn. NibePilot säger nu det och visar vilken priskälla som faktiskt används. Tibber hämtas med kvartspriser. Nytt `sensor.nibepilot_elpris` publiceras till Home Assistant.
- **Felrapporter på GitHub:** nytt formulär på svenska och engelska, länkat från Diagnostik & Logg.
- **Tester:** tester som låste fast det gamla beteendet (gamla S-register, myUplink-skrivningar, klämning, kurvlutning vid återställning) är omskrivna till att kräva det nya.

## 1.9.14 (2026-12-11) — S-serie Modbus TCP: HA-registren är +1 mot NibePilots karta (off-by-one)

- **Off-by-one i S-seriens Modbus TCP-register (Oscar Sandstedt, F2050 + VVM S325):** Home Assistant numrerar S-seriens Modbus-entiteter med suffix = 30001 + Nibe-register-ID för inregister och 40001 + ID för hållregister, medan NibePilot sedan 1.9.7 använt 30000 + ID / 40000 + ID för de låga registren — alltså ett för lågt. Verifierat mot HA-integrationens källdata (yozik04/nibe: `s320_s325.json` + `s1155_s1255.json`), Oscars egen pumpexport (Register = Nibe-ID) och hans live-värden i HA. Följden var att ALLA hans S-entiteter underkändes i profilvalideringen (\"Overifierad för profil\"), inte bara framledning. Den första 1.9.14-fixen (bara 30006 som framlednings-alias) var därför för snäv; den är nu breddad till hela registermappen.
- **Korrigerade suffix (gamla suffixen är fortsatt tillåtna, additiv fix):** Utetemp 30001 → **30002**, framledning 30005 → **30006** (30005 vinner fortsatt när båda finns), retur 30007 → **30008**, varmvatten-topp 30008 → **30009**, varmvattenladdning 30009 → **30010**, köldbärare in 30010 → **30011**, köldbärare ut 30011 → **30012**, värmekurva S1 40026 → **40027**, kurvjustering S1 40030 → **40031**, VV-behovsläge 40056 → **40057**. Där båda suffixen finns vinner det korrekta (40027/40031/40057 före 40026/40030/40056). Höga register var redan rätt (frånluft 30020, avluft 30021, prioritet 31029, larm 31976) och är orörda. F-serie/NibeGW och myUplink berörs inte.
- **30008-gåtan löst:** Pumpexporten säger att Nibe-ID 8 är varmvatten-topp (BT7) och Oscar sa att hans HA-30008 är retur — båda stämmer: HA 30008 = Nibe-ID 7 (returledning BT3) och HA 30009 = Nibe-ID 8 (varmvatten-topp BT7). Den gamla kartan tog 30008 för varmvatten-topp; det var fel under HA-numreringen.
- **Köldbärar-exclude var också fel:** Discovery uteslöt 30011 från `brine_in` (gammal karta: 30011 = köldbärare ut) — men 30011 ÄR köldbärare in (BT10), så `brine_in` kunde aldrig mappas. Exclude-mönstren är korrigerade till den nya kartan (`brine_in` utesluter nu 30012, `brine_out` utesluter 30011).
- **Samma +1-fel i profil-guardarna:** Backend- och frontend-guardarna som ska stoppa S-register i F-profiler (nibegw/myUplink) kände bara 40026/40030 — 40027/40031/40057 är nu också S-only där. 40026/40030 står medvetet kvar utanför S-only-mängden: 40026 är även F-seriens frånluftsregister under NibeGW och får inte blockeras där.
- **Overifierat, lämnas orört:** 40697 (extra VV) och 40940 (GM-skrivregister) finns inte i någon av modellernas registerfiler och är fortsatt overifierade. Gradminuter hållregister 11 → HA 40012 var redan rätt.
- **Tester:** 10 tester i `tests/test_fix_1914_supply_30006.py` (varav 6 nya) bevisar med Oscars verkliga entitets-ID:n att 30002/30006/30008/30009/30010 passerar validering och mappas under `modbus_tcp`, att 30005 fortsatt vinner för framledning, att köldbärare 30011/30012 mappas på S1256, att 40027/40031/40057 valideras och vinner över gamla suffix, att gamla suffix fortsatt valideras (inget bryts) och att de nya S-suffixen avvisas under nibegw-profilen.

## 1.9.13 (2026-12-11) — Mätt elpatron- och förbrukningsöverblick (vecka/månad/6 mån/år) + kostnad, jämförelse och COP-utredning

> **Designprincip för hela 1.9.13 — funktion följer pumpens förmåga; externa mätare är additiva, aldrig krav:**
> Gating, varningar och tillgängliga funktioner utgår från vad pumpen själv kan (inbyggda mätningar, register, funktioner). En extern elmätare lägger bara till funktioner när mappade värden finns — saknas värden är funktionen tyst avstängd, utan varning och utan krav-text. Att inte ha en elmätare är normalt. Varning är okej bara för pumpens egna mätningar: elpatroneffekten (register 43084, som pumpen själv rapporterar) varnar vid saknad mappning via `heater_power_mapped: false`, och detsamma skulle gälla inbyggd förbrukningsmätning på nyare pumpar (`pump_self_measures_consumption`) — men ingen pumpmodell har en sådan verifierad mätning ännu (se COP nedan), så för F1245 döljs förbrukningsdelen helt enkelt tyst. En genomgång av backendens gating/varningar/validering i 1.9.13 hittade inget ställe som kräver en extern mätare: peak shaving, solöverskott och advisor behandlar saknade effektvärden som "funktionen av", och `config_warnings` innehåller bara laddningsproblem (korrupt config, rensningar, okända nycklar, ogiltig tidszon) — aldrig krav på elmätare.

- **Mätt elpatronenergi (P1-4/E3):** `heater_power` integreras nu över tid till `aux_heater_kwh_24h` (samma mönster som `measured_kwh_24h`) och till kolumnen `heater_kwh` i `daily_summary` (med migrering). Advisor använder det mätta värdet; `*3,0`-regeln finns bara kvar som fallback när `heater_power` saknas och flaggas då som uppskattning (`aux_heater_kwh_estimated: true`). Elpatronhändelser loggas i beslutsloggen (E2): övergång `heater_power` 0 → >0,1 kW skriver `log_decision("heater", …)` med tidpunkt och effekt ("Elpatronen startade (6.0 kW)."), och stopp loggas likadant. I varje `daily_summary`-rad finns `heater_kwh` (mätt kWh eller null vid saknad data) och `heater_kwh_estimated` (alltid false — dygnsvärden är bara mätta, aldrig uppskattade).
- **Överblick per fönster (E3):** `heater_kwh_windows`, `house_kwh_windows` och `pump_kwh_windows` i stats-svaret: `{"7d", "30d", "180d", "365d"}` med `kwh`, `days_measured`, `days_total` och `complete`. Dygn utan data exkluderas från summan och räknas aldrig som 0; `kwh` är null (inte 0) när `days_measured == 0`; `complete` är true bara när alla dygn i fönstret har data. Husförbrukningen kommer från mappad huselmätare (house net, signerad integration: import positiv/export negativ) och pumpförbrukningen från mappad pumpeffektsensor — eller pumpens egen energimätning där den finns (`pump_energy_self_measured`, idag alltid false: ingen pump har en verifierad egen energimätning i NibePilot). Flaggor: `house_power_mapped`, `pump_power_mapped`, `heater_power_mapped`, `pump_self_measures_consumption` (true bara när pumpmodellen har inbyggd förbrukningsmätning — F1245 = false). Varje fönster/källa är oberoende: en omappad källa ger null-fönster bara för sig själv, aldrig för de andra.
- **Kostnad i kronor per fönster:** Varje fönsterobjekt har nu `cost_sek` och `cost_complete`. Beräkningsmetod: samma tidsintegration som `pump_cost_sek` i dygnsrollupen — varje telemetrisamples energi (kW × dt) multipliceras med samplets aktuella elpris (Tibber/spot, telemetrikolumnen `price`, kr/kWh) och summeras per dygn; fönstrets kostnad är summan av dygnens kostnader. Partiell kostnad (granskning P3-1): `cost_sek` är summan av de mätta dygn som har prisdata — saknar ett mätt dygn prisdata nollas inte längre hela fönstret, utan `cost_complete: false` markerar att kostnaden bara täcker delar av fönstret ("kostnad delvis beräknad" i UI). `cost_sek` är null bara när inget mätt dygn har prisdata — aldrig ett påhittat pris; kWh visas då utan kr. Nya dygnskolumner `heater_cost_sek`/`house_cost_sek` (med migrering; `pump_cost_sek` fanns redan).
- **Jämförelse med föregående period:** Varje fönsterobjekt har `prev_kwh`, `prev_cost_sek`, `prev_complete`, `diff_kwh`, `diff_cost_sek` och `diff_pct`. Föregående period är samma längd, direkt före aktuellt fönster (7d-fönstret jämförs med de 7 dygnen före det, osv.). Saknas data för föregående period är alla jämförelsefält null — inte 0; `diff_pct` är null även när föregående period mättes till 0 kWh. `prev_complete` är true bara när alla dygn i föregående period är mätta. Nytt fält `prev_days_measured` (granskning P3-4): vid ofullständig föregående period visar UI dess dygnsräkning ("föregående period ofullständig: X av Y dygn mätta") intill jämförelsen.
- **COP — pumpens verkningsgrad (utredning, ej implementerad som funktion):** `cop_available` är false för alla modeller i 1.9.13, `cop_24h` är null och `cop_windows` är null — COP döljs tyst, utan varning, eftersom ingen modell har en verifierad entitet för producerad värme. Det finns inget direkt COP-register på F- eller S-serie; COP måste beräknas som producerad värme / elinsats. S-serien är nu verifierad i Nibes officiella dokument M12676EN (TIF EN 2512): energiregister 1575–1585 (u32, /10 kWh, FC04) — 1577 värme komp+tillsats, 1585 värme enbart kompressor, 1575/1583 varmvatten, 1581 pool — samt 2166 "Instantaneous used power" (u32, /10 W, FC04). Kvar att verifiera live per modell/firmware: 2166 saknas enligt användarrapporter på vissa modeller (t.ex. S320-exporten; tillagt via firmware ~2.14.8 på S1255), och en verklig HA-entitetslista per modell/anslutning som visar att registren faktiskt exponeras. F-serien 44300 "Accumulated Energy Heat Cpr and Add" och 44308 "Heat Cpr" (u32, /10 kWh, kumulativa räknare) är fortsatt overifierade — listade för F1x45 (inkl. F1245) i openHABs Nibe Heatpump-binding och ModbusClouds MODBUS 40-guide, men inget officiellt MODBUS 40-dokument har lästs direkt; elinsatsen för F-serien har inget register utan måste komma från mappad pumpeffektsensor. myUplink-parameternamn för samtliga är overifierade. Saknas för verifiering: (1) en verklig HA-entitetslista per modell/anslutning som visar att värmeregistren faktiskt exponeras (NibeGW-telegram rymmer max 20 register, konfigurerade i ModbusManager — 44300/44308 ingår inte i standardtelegrammet), (2) myUplink-parameternamn. COP planeras i 1.9.14 för S-serie via Modbus TCP efter testarbekräftelse; F-serie och myUplink förblir dolda. Ingen styrlogik ändrades för COP i 1.9.13 (endast visning, och den är av tills verifiering finns). Beslutad fönsterform (granskning P3-3): när COP implementeras bär varje `cop_windows`-fönster samma basnycklar som ett kWh-fönster (`kwh`, `days_measured`, `days_total`, `complete`, `cost_sek`, `cost_complete`, `prev_kwh`, `prev_cost_sek`, `prev_days_measured`, `prev_complete`, `diff_kwh`, `diff_cost_sek`, `diff_pct`) plus `cop`, `heat_kwh` och `elec_kwh`, där `kwh` är producerad värme (= `heat_kwh`) och `cop` = `heat_kwh / elec_kwh`. Frontend-kortet läser redan denna form.
- **E4 — steg/drifttid som egen entitet (utredning, ej implementerad):** Samma verifieringsbar som för COP. Kandidater: F-serien 43416 (kompressorstarter, s32), 43420 (drifttimmar, s32, h), 43081 (tillsatsdrifttid, h), 43091 (tillsatsstatus); S-serien 1083 (starter), 1087 (drifttimmar), 1029 (tillsatssteg). S-seriens 1083 och 1087 är bekräftade i Nibes officiella M12676EN (s32, h) — live-exponering per modell/firmware är dock overifierad, så de är inte implementerade som entiteter ännu. 44300/44308 och 43230 är levererad värme (termiska kWh), inte elförbrukning, och får aldrig användas som förbrukning. `pump_self_measures_consumption` är false för alla modeller tills vidare; S-seriens 2166 är dokumenterad som overifierad kandidat.
- **P1: Failsafe kan återställa VV-perioden (P1-1):** `hotwater_period` undantas från load-rensningen när backup-snapshoten innehåller ett värde för den — annars kunde en blockerad VV-period (47134=0) bli permanent efter omstart när profilen var overifierad. Utan snapshot-värde rensas mappningen som förr.
- **P1: Partiella skrivningar (P1-2):** `_last_write_ts` sätts bara vid en fullständigt lyckad skrivcykel. Vid delvis skrivning (någon skrivning misslyckades eller hoppades över p.g.a. backoff, via `ha.last_apply_any_failed`) hålls tidsstämpeln tillbaka och nästa cykel försöker igen trots skrivintervallet (`_write_retry_pending`, skickas som `force_write` till valideringen) tills en hel cykel lyckas.
- **P1: COP-blind prisstyrning (P1-5, säkra delen):** Negativa prisoffsetar dämpas nu alltid vid kyla (kalldämpning i `_eval_price`): full sänkning över −5 °C, 60 % vid −10 °C, 20 % vid −15 °C och därunder (`cold_damp_factor` i prisresultatet). Höjningar (billiga timmar) dämpas aldrig. Elpatronvakten + inomhusgolvet är fortsatt opt-in avsiktligt (dokumenterat i koden): deras GM-trösklar är pumpspecifika, och att slå på dem tyst skulle kunna blockera legitim uppvärmning.
- **P2: POST-rutter ger aldrig 500 efter sparad config (P2-1):** Alla POST-rutter som kör en styrcykel går via `_safe_run_cycle` (90 s total timeout för handlen, tidigare saknades total timeout helt) och svarar 200 med `cycle_error` + senaste kända utvärdering i stället för 500. `get_bootstrap`/`get_live_state_readonly` kraschar inte heller om den första cykeln misslyckas.
- **P2: Skriv-backoff rensas när HA återhämtat sig (P2-2):** När en telemetriläsning lyckas efter en misslyckad rensas backoff per entitet för entiteter som nu är läsbara och friska; entiteter som fortfarande saknas/är otillgängliga behåller sin backoff, och en enbart lyckad läsning rensar aldrig backoff för rena skrivfel.
- **P2: Demo-läge autentiseras (P2-3):** `demo_simulator` accepterar tillståndsändrande anrop (POST m.fl.) bara från loopback (127.0.0.1/::1); GET är fortsatt öppet (skrivskyddat). Lokal loopback-demo påverkas inte.
- **P2: Ogiltiga numeriska värden kraschar inte pris/väder (P2-4):** try/except runt alla `float()`-konverteringar i Tibber-hämtning, HA-prissensor och spot-API samt i HA-väderprognos och Open-Meteo — felaktiga värden/timmar hoppas över med varningslogg.
- **P2: Sanerade värden persistas vid laddning (P2-5):** Undantagsvägen vid laddning persisterar nu när saneringen ändrat något (inte bara vid "Rensad "-varningar), och normala vägen persisterar även när okända nycklar strippats — annars återkom varningen vid varje omstart.
- **P2: Tibber-token i klartext (P2-6):** Token flyttas transparent till separat fil `tibber_token.json` (behörighet 0600) i samma datakatalog vid laddning; `config.json` skrivs om utan den. Befintlig separat fil vinner vid konflikt. Token finns kvar i minnet (priskällan behöver den) och maskeras som förr i API-svar. En load-rensning kan aldrig radera en lagrad token.
- **P2: `stale_sensor_max_min` i schemat (P2-7):** Nyckeln finns nu i `DEFAULT_CONFIG` (`safety.stale_sensor_max_min: 150.0`, minuter) och i `_RANGE_RULES` (1…1440).
- **P2: myUplink-skrivningar kräver parameternamn/markör (P2-8):** För `myuplink`-profilen kräver skrivmål nu ett känt myUplink-parameternamn (t.ex. `heating_offset`, `heating_curve`, `degree_minutes`, `current_value`, `hot_water_demand`/`hw_mode`) eller matchande `climate_system_N`-markör — ren semantisk ordmatchning räcker inte längre när det inte finns verifierade register att falla tillbaka på. Nycklar utan känt parameternamn behåller den semantiska kontrollen.
- **P2: myUplink-detektering (P2-9):** En enstaka stark namnträff (t.ex. `heating_offset`, `heating_curve`, `hot_water_demand`, `start_compressor`) räcker nu för att migrera `"auto"` till `myuplink`. Rena register-ID:n och tom config är fortsatt oavgörbara (fail-closed för Modbus TCP-användare).
- **P2: Fläkt "normal" → 0,0 (P2-10):** Vid klampning till entitetens `[min, max]` loggas/returneras nu det faktiskt skrivna steget (t.ex. 1.0 på en 1–4-entitet) i stället för det begärda 0.0.
- **P2: GM-broms död logik (P2-11):** Villkoret `cur_dm < (dm_start + dm_reset_value)` (−260) var alltid underförstått av `cur_dm < dm_start − 15` (−75) och är borttaget; bromsen använder nu bara den avsedda tröskeln. Beteendet är oförändrat (den döda grenen avgjorde aldrig något); `dm_reset_value` finns kvar i schemat för kompatibilitet men läses inte längre av bromslogiken.
- **P2: Hysteres även för S2–S4 (P2-12):** Samma 0,55 K-hysteres (med egen återgång-till-bas) som S1 gäller nu S2–S4 i `_combine_and_guard` — tidigare avrundades S2–S4 direkt till steget och kunde hoppa ±4 K på en cykel.
- **P3:** Schema visar null i stället för 0,0 °C vid blockerade timmar (P3-1); okända nycklar varnas och strippas vid laddning i stället för att tappas tyst (P3-3); ogiltig `time_zone` valideras och varnas (återställs till `Europe/Stockholm`) i stället för tyst fallback (P3-4); demodata är markerad som demo (`is_demo`/`demo_data`, P3-5); `publish_status_sensors` publicerar bara vid verifierad profil (P3-6); luckor i dagssummeringen markeras med `has_gaps` (P3-7); Tibber-fel vid `source=tibber_api` faller tillbaka till spot-API (SE1–SE4) med varningslogg (P3-8); fel i `evaluate()` ger ett säkert svar (grundkurva, `evaluation_failed: true`) i stället för att abortera hela cykeln (P3-9); fabricerade schemapriser (0,85 kr/kWh) markeras med `price_unknown: true` (P3-12); `heater_power` konverteras W→kW som hus-/pumpeffekt (P3-18); advisor-besparingar markeras som uppskattningar (`saving_estimated: true`, `savings_estimated: true`, P3-22).
- **P3 — medvetet oförändrat (dokumenterat i kod + här):** Korrupt config backas upp även vid ett enstaka ogiltigt fält (P3-2, namnet "corrupt" är missvisande men backupen är enda kopian av filen före sanering; befintliga tester assertar beteendet); sommarvärdet `dm_override_final = 100.0` är avsett (P3-11); offset-nollställningen vid larm är bara kosmetisk eftersom `SafetyValidator` blockerar alla skrivningar vid larm (P3-10). Varmvattenstopptemperaturer skrivs aldrig avsiktligt; steggränsens standard 0 är avsiktligt (obegränsad).
- **Oberoende granskning av 1.9.13 (1 P1 + 3 P2 + 12 P3, alla fixade):**
  - **P1 — myUplink-allowlisten blockerade Oscars VV-entitet:** `hotwater_demand_mode`-sluggarna saknade `comfort_mode`/`comfort`/`komfortlage`, så `select.nibe_s325_comfort_mode` validerades bort och VV-läges-skrivningar hoppades över tyst. Sluggarna är tillagda; övriga allowlist-nycklar granskades mot discovery-regexen (även `degree_minutes_write` fick svenska `aktuellt_varde`). Bare `"offset"` för kurvjustering blockeras fortsatt avsiktligt (ingen myUplink-parameterevidens) — se P2-3.
  - **P2 — `cycle_error` når nu UI:** POST-svar med `cycle_error` (sparad config men kraschad styrcykel) visade förut "sparad/lyckad". `NP.api` visar nu en toast med i18n-nyckel (`cycle_error_toast`, sv+en) vid varje POST med `cycle_error`.
  - **P2 — fri text kringgår pickerns blockering:** Spara validerar nu alla entitetsval med pickerns egen `entityWarnClass` (även i startguiden) — blockerade val stoppar sparandet, overifierade kräver bekräftelse. Auto-discovery fyller bara formuläret (kräver Spara), så det täcks också. Entiteter som saknas i katalogen kan inte klassas här; backend blockerar deras skrivningar fail-closed.
  - **P2 — blockerade befintliga mappningar syns:** Vid laddning varnas nu (logg + `config_warnings`) för varje lagrad skrivmappning som myUplink-allowlisten blockerar — mappningen behålls, inget rensas, och varningen tvingar inte simulering. Gäller bara myUplink-profilen (enda profilen med P2-8-skärpningen).
  - **P3:** Partiell kostnad i stället för allt-eller-inget (se ovan); `prev_days_measured` (se ovan); beslutad COP-fönsterform (se ovan); 24h-elpatronenergi visar nu advisor-fallbacken (`*3,0`) som separat fält `aux_heater_kwh_24h_estimated` märkt "(uppskattat)" när inget mätt värde finns — `aux_heater_kwh_24h` är fortsatt bara mätt; döda "(uppskattat)"-markörer i dygnstabell/tooltip borttagna (dygnsvärden är bara mätta); "Elpatron igår" slås upp på gårdagens datum, inte via index; fabriksåterställning bevarar Tibber-token (tidigare raderades `tibber_token.json` tyst och prisstyrningen föll tillbaka till spot-API); skriv-backoff rensas vid läsåterhämtning bara när backoffen kom från ett anslutningsfel (entitetsspecifika skrivfel behåller sin backoff); kalldämpningsnotis visas bara när faktorn < 1,0 (inte vid exakt −5,0 °C); diagrammets "⚡ max 3 kW"-etikett ritas bara när elpatrondatan finns och arean är raka linjer (inte "stegad yta"); döda i18n-nycklar `cons_no_data`/`cons_windows_title` borttagna; no-op-raden `stats["aux_heater_kwh_24h"] = stats.get(...)` borttagen; totalt skrivfel loggas nu i beslutsloggen ("Skrivning misslyckades helt …"); `start_compressor` accepteras av frontend-pickern som start-GM (backend-discovery kräver fortsatt DM-enhet eller start+DM-ord, per befintligt test); `ControlEngine` utan `data_dir` får en egen temp-katalog för VV-AI-store i stället för delade `/tmp/nibepilot_demo/vv_ai_profile.json` (produktion påverkas inte — `NibePilotApp` skickar alltid `data_dir`).
- **Tester:** 138 tester passerar (66 befintliga + 44 nya i `tests/test_fix_1913_backend.py` + 6 i `tests/test_fix_1913_regression.py` från granskningen + 12 nya för granskningsfixarna + 10 nya i `tests/test_fix_1913_inactive_entities.py` för blänkaren), inklusive regressionstester för varje fixat P1- och P2-fynd, E3-integration, fönsteraggregering (rätt dygn, dygn utan data exkluderas), kostnad med/utan prisdata, jämförelse med/utan föregående period, `diff_pct` null vid föregående 0, W→kW-konvertering, P2-6-migrering, designprincip-fallen (F1245 utan extern mätare → null-fönster + inga varningsflaggor; F1245 med mappad mätare → fönster aktiveras; pump med inbyggd mätning men omappat värde → varningsfallet flaggas) samt COP (`cop_available` false + inga COP-fält). S-serie/myUplink är mock-testat — ingen verifiering på riktig S-hårdvara har kunnat göras här.
- **Efter uppgraderingen:** Befintliga Tibber-token migreras automatiskt vid första starten (ingen åtgärd behövs). Demoläge som nås annat än via loopback får 403 på POST — lokal användning påverkas inte. Fabriksåterställning bevarar Tibber-token (tidigare raderades den tyst).
- **Blänkare för inaktiva entiteter (config-fliken):** Ny endpoint `GET /api/inactive-entities` (`find_inactive_entities`) kör samma discovery som `/api/discover` (samma regler, samma gating som UI-fälten) och jämför mot lagrade mappningar. Bannern ovanför entitetslistan visar entiteter som kan sättas på — klickbara rader hoppar till rätt fält — och skiljer tre tillstånd: (1) tillgänglig att mappa, (2) finns i HA men otillgänglig (`unavailable`/`unknown`) — måste kontrolleras/aktiveras i HA först, (3) valfri plats utan kandidat, visad dämpad som valfri, aldrig som fel. Gated-off nycklar utan kandidat (t.ex. S4-fält vid ett klimatsystem) visas inte alls; redan mappade nycklar visas inte; saknade kärnsensorer utan kandidat visas inte (inget att slå på). Begränsning: Home Assistant exponerar inaktiverade entiteter (entity registry) bara via WebSocket API — den här klienten pratar bara REST (`/states`), och register-inaktiverade entiteter saknar state-objekt och syns därför inte alls. Bannern kan bara se entiteter som finns i state-maskinen men rapporterar otillgänglig, och de märks "otillgänglig", aldrig "inaktiverad" (det är inte samma sak).

### Frontend (1.9.13)

- **Elpatron — synlighet (P1-3, E1, E2, E3, P3-19):** Elpatronen (`heater_power`, kW) är nu en valbar serie i 24h/7d-historikdiagrammet, med egen kW-skala som röd yta (raka linjer mellan mätpunkterna), egen toggle i legenden och egen rad i tooltipen. Svarar på "var elpatronen på igår, när?" med befintlig data. Fördelningsbaren på Översikt har ett eget tunt rött eltillsatssegment (andel av dygnet + timmar; eltillsatsen är en delmängd av värme/VV-tiden och staplas inte i 100%-baren). Mätt elpatronenergi visas i KPI-raden (kWh/24h och kWh igår — gårdagens rad slås upp på datum, inte via index) och i dygnstabellen (ny kolumn "El (kWh)" som bara visas när data finns); när inget mätt värde finns visas advisor-fallbacken (`timmar × 3,0`) i ett separat fält märkt "(uppskattat)". Mätt värde byts aldrig ut mot schablon i UI. Varning när elpatronen är omappad: "Elpatron ej mappad — timmar = 0 är inte ett mätvärde" (gäller pumpens egen mätning, register 43084).
- **Energiöverblick — elpatron + elförbrukning (vecka / månad / 6 mån / år):** Nytt kort på Översikt med fyra fönster (senaste veckan, månaden, 6 månaderna och året), i samma mönster som befintliga tidsfönster. Elpatronfönster: saknat fönster visar "Ej mätt", aldrig 0 som om det vore ett mätvärde; vid ofullständig mätning står "X kWh (Y av Z dygn mätta)". Förbrukningsfönster (hus/pump): varje kort visas bara om dess värden finns, annars döljs det tyst — ingen varning, ingen krav-text om att mappa elmätare. Pumpkortet märks med "pumpens egen mätning" när `pump_energy_self_measured` är true. Varning visas endast när `pump_self_measures_consumption` är true och pumpens förbrukningsvärde saknas/är omappat (nyare pumpar med inbyggd mätning). F1245 har ingen inbyggd förbrukningsmätning och varnar därför aldrig för detta. Frontend läser alla fält defensivt: saknas de visas saknas-tillstånd för elpatronen och förbrukningsdelen döljs tyst.
- **Kostnad, jämförelse och COP:** Varje fönster i elpatron-, hus- och pumpkorten visar "X kWh · Y kr" när backend beräknat en kostnad (`cost_sek`). Saknas kostnaden (`cost_sek` null) visas kWh ensamt med markeringen "kostnad kunde inte beräknas" — aldrig ett påhittat pris. En kostnad som bara täcker delar av fönstret (`cost_complete` false) märks "kostnad delvis beräknad" (backend summerar nu de dygn som har prisdata). Jämförelse med föregående period i varje fönster: "mot föregående period: +12,0 kWh (+8 %) · +9 kr" när diff-data finns; saknar föregående period data (diff-fälten null) visas ingen jämförelse alls — inte 0; vid ofullständig föregående period visas dess dygnsräkning ("föregående period ofullständig: X av Y dygn mätta", från `prev_days_measured`). COP: nytt kort i energiöverblicken med COP per fönster (7d/30d/180d/365d) med undertext "X kWh värme · Y kWh el" och dygnsräkning vid ofullständig mätning, samt COP 24h som egen ruta i KPI-raden. COP visas bara där `cop_available` är true och värdet finns; annars döljs delen tyst — ingen varning, ingen krav-text. Ingen styrlogik ändrad.
- **Konfigurationsvarningar (P1-6):** `config_warnings` från bootstrap/live-state lagras nu och visas som lista i Diagnostik ("Varningar vid inläsning av konfiguration"). Tidigare exponerade backend varningarna men gränssnittet visade dem aldrig.
- **Entitetspickern (P1-7, P2-14, P2-18):** Temperatur-pickern kan inte längre rekommendera fel givare åt båda hållen: pumpgivare (BT*, utetemp, fram/retur, köldbärare, varmvatten eller Nibe-registernummer) rekommenderas aldrig som inomhusgivare, och en rumstermometer utan register/namnmatch rekommenderas aldrig som BT2/BT1. BT50 (Nibes rumsgivare) är fortsatt tillåten som inomhusgivare. `dm_start_heating` kräver nu "start"-semantik (register 47206 eller start + GM/kompressor i namnet) — aktuell-GM-sensorn (43005) rekommenderas inte längre som start-GM. Varningstagen blockerar nu: entiteter märkta "Inkompatibel skrivdomän" eller "Overifierat skrivmål" kan inte väljas alls; övriga overifierade entiteter kräver bekräftelse. Under en globalt overifierad (Auto-)profil krävs ingen bekräftelse per val — den varningen täcks av den globala bannern. Spara validerar nu alla entitetsval med pickerns egen varningsklass (även i startguiden) — blockerade val stoppar sparandet, overifierade kräver bekräftelse. `start_compressor` accepteras av pickern som start-GM (backend-discovery kräver fortsatt DM-enhet eller start+DM-ord).
- **Sparmodell & direktreglage (P2-15, P2-16):** Enhetlig och tydlig sparmodell: direktreglagen på Kurva-fliken har nu ett synligt "Sparas direkt"-chip i kortrubriken (undertexten sa det redan). Vanliga formulär sparas fortsatt via Spara i sparlisten. Direktreglagen har felhantering med rollback: misslyckas sparningen återställs det visade värdet och en toast visas. POST-svar med `cycle_error` (sparad config men kraschad styrcykel) visar nu en toast i stället för "sparad/lyckad".
- **Numeriska fält (P2-17):** `numField` har nu min/max från backendens intervall (latitud/longitud, tillsatsstart-GM, solfaktor, RMU-portar) och `collectPatchFromDom` hoppar över tomma fält (blir inte längre 0) och ogiltiga värden (blir inte längre NaN/null) samt klampar till fältets gränser.
- **Schema & diagram (P2-19, P3-12, P3-13, P3-14, P3-16):** Schemat visar "—" i stället för framledning som innetemperatur när inomhusgivare saknas (även i pumpens display i schemat). Pris-okända schematimmar (`price_unknown`) markeras med grå markering och tooltipen säger att priset är okänt/fabricerat. Saknad data blir null i stället för 0 i schema- och väderdiagrammen (linjen bryts i stället för att ritas som 0 K / 0,0 °C). Tidsbaserad x-axel i historik-, inomhus- och dygnsdiagrammen (luckor visas som riktiga tidsglapp, inte komprimerade). Historikens tooltip visar bara aktiverade serier. Diagrammets "⚡ max X kW"-etikett ritas bara när elpatrondatan finns.
- **Auto-profil (P2-20):** "Auto"-varningen är nu global: en banner visas på alla flikar så länge profilen är overifierad, med tilläggstext när Skarp drift är på, och samma varning visas i bekräftelsemodalen för Skarp drift.
- **Småsaker (P3-15, P3-17, P3-20, P3-21):** Dygnstabellen talar om att den visar de senaste 60 dygnen (CSV har alla dygn); när färre dygn finns står hur många som visas. Beslutsloggen talar om att den visar de senaste 35 raderna. `cap_history_chart` säger inte längre "senaste dygnet" utan beskriver valt tidsfönster (12h–7d). Död modulstrip på Översikt borttagen (flikprickarna finns kvar). Hårdkodad svenska flyttad till i18n: borrhål 2-etiketter, hemsensoretiketter, husprofil-val, VV-panelens etiketter, veckodagar i VV-AI-diagrammet (via Intl) samt effektvaktsbeskrivningen, som nu formuleras additivt ("Aktiveras när en effektmätare finns mappad … utan mätare är funktionen tyst avstängd") i stället för att kräva mätare. Granskat enligt principen ovan: ingen annan varning, info-text eller validering i de berörda vyerna kräver en extern mätare. Kvarvarande "kräver …"-texter gäller pumpens egna funktioner (klimatsystem, bergvärme, ventilation, VV-AI, RMU-40) eller myUplink Premium för skrivning, inte externa mätare.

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
