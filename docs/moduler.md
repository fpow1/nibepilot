# Moduler och beräkningar

Anslutning och vilka entiteter som ska vara på: [anslutning.md](anslutning.md). Modellmatris och registerkällor: [modellmatris.md](modellmatris.md). Checklista register för register: [nibepilot/DOCS.md](../nibepilot/DOCS.md).

## Pumpar som vyn anpassar sig efter

Startguiden och *System & Entiteter* har en dynamisk modellväljare för 22 konkreta Nibe-modeller (plus Anpassad). När du väljer modell anpassas serie (`F`/`S`), pumptyp, kompressortyp, registertips och rekommendationer automatiskt:

- **Bergvärme** (F-serie: `F1145`, `F1245`, `F1155`, `F1255`, `F1345`, `F1355`; S-serie: `S1155`, `S1156`, `S1255`, `S1256`; valfri FLM): 1–2 borrhål, BT10/BT11 och GP2.
- **Frånluft** (`F370`, `F470`, `F730`, `F750`, `S735`): frånluftskanal, avluft och fliken Ventilation.
- **Luft/vatten** (`F2040`, `F2050`, `F2120`, `S2125` + `VVM`, `SMO` eller `SMO S40`): utedel och förångare BT16 (samt notis om extern varmvattenberedare vid separat VVM/SMO).
- **On/Off** läser kompressorstatus (`43427` m.fl.). **Inverter** visar frekvens (`43136` m.fl.) i Hz.
- **1–4 klimatsystem**.
- **Driftläge:** Auto rekommenderas (meny 4.2 på F-serien). Då stoppar pumpen själv värmen när utetemperaturen når stopptemperaturen för värme (`47375`). Det separata Sommarläget togs bort i 1.9.22, eftersom värmespärren `47371` enligt NIBE:s registerlista bara verkar i *Manuellt* eller *Endast tillsats*. NibePilot läser driftläget `47137` om entiteten är kopplad och visar ett tips om pumpen står i Manuellt, men skriver aldrig till det. **Bortaläge** sänker kurvan/varmvattnet och kan förses med **Planerad hemkomst** (`datum + tid`): då beräknar NibePilot automatiskt förvärmningstid (`2–36 h` utifrån golvvärme/`combo`/radiatorer, tröghet, temperatursänkning, pumptyp — frånluft `×1,6` — och utetemp, med Elpatronvakten aktiv). När förvärmningen har startat låses den till hemkomsten (`preheat_state.json`, `1.9.64`), varmvattnet sätts på minst **Normal** de sista `3 h` före ankomst, och uppnådd uppvärmningstakt (`°C/h` per utetempband) lärs in efter varje avslutad förvärmning i Skarp drift. Bortaläget avslutas (och synkar av kopplad HA-entitet) automatiskt vid hemkomst.

## Inomhus och gradminuter

Kurvbidraget räknas på ett **30/45/60-minuters** medel av rumsgivaren (efter *Styrningens tempo*), så en öppen dörr inte startar kompressorn. Vid kort givarbortfall (t.ex. under en omstart av Home Assistant) hålls senaste utjämnade värdet i upp till **10 minuter** (`1.9.65`, `#115`) innan innetermen släpps:

$$\Delta_{\text{inne}} = (T_{\text{mål}} - T_{\text{inne}}) \cdot \text{förstärkning}$$

Dödzon är oftast `±0.2 °C`. Ligger rummet över mål sänks kurvjusteringen, högst 1 K per skrivning. Från 1.9.15 skriver NibePilot aldrig gradminuter: den gamla GM-bromsen (lyfta GM mot `-60` eller sätta `+100` vid braskamin) är avstängd, eftersom en felskrivning där kan stoppa värmen. Läses gradminuter bara från en skrivbar `number.*`-entitet markeras värdet som omätt (`~... GM`) i gränssnittet, triggar inte automatiska GM-skydd (GM-broms, snabbstart GM eller Elpatronvaktens GM-gräns) och sparas inte som mätt historik; saknade värden lämnar luckor i graferna i stället för att ritas som `0`.

**Valbart vädrings- & chockfallsskydd (`indoor.draft_guard_enabled`, av som standard):** Om en rumsgivare dyker snabbt inom 30 minuter (standard `0,6 °C`, ställbart `0,3–2,0 °C`) fryser skyddet tillfälligt en referenstemperatur från före fallet (högst upp till måltemperaturen) under upp till vald hålltid (standard `45 min`, ställbart `15–120 min`). Det skyddar både inomhusregleringen och elpatronvakten från att skicka ut skållhett vatten vid öppet vädringsfönster eller lokal kyla vid givaren, samtidigt som den verkliga mätta temperaturen alltid visas i gränssnittet. Skyddet släpper direkt när rummet hämtar sig inom `0,2 °C`, eller som nödsäkerhet om temperaturen faller `≥ 3,0 °C` under mål eller `≤ 10,0 °C`. Enstaka spikhack uppåt filtreras bort, och normal långsam nedkylning triggar inte skyddet.

## Väder

Prognos kommer från SMHI/Open-Meteo (koordinater, ingen nyckel, inklusive sol i `W/m²`) eller från en `weather.*`-entitet. Saknar väderentiteten prognosattributet hämtas timmarna via `weather.get_forecasts`. Prognosen kalibreras mot utegivaren BT1. 36-timmarsgrafen räknar väderpåslaget mot prognosen för den timmen, inte mot temperaturen just nu, och visar 1 h historik + fulla 36 h framåt (upp till 160 slots även vid kvartspriser) med live **"Nu HH:MM"**-markör och skuggad förfluten tid. I Skarp drift ger ett avbrott påslag `0` när cachen har gått ut.

Kurvfaktorn följer Nibes kurva (`47007`):

$$\text{kurvfaktor} = \frac{\text{kurva} \cdot 1.2 / 10}{(\text{kurva} / 10) + 1}$$

Vindkyla använder samma formel som NibePi:

$$T_{\text{köldeffekt}} = 13.12 + 0.6215 \cdot T - 13.956 \cdot v^{0.16} + 0.48669 \cdot T \cdot v^{0.16}$$

Stark sol på dagen sänker kurvan i förväg.

## Elpris

Kvartspris och timpris läses från Nord Pool, Tibber eller Energi Data Service i Home Assistant, från Tibber API, eller från elprisetjustnu.se (`SE1–SE4`).

- **Smart Trading** delar dygnet i fem nivåer, från mycket billigt till mycket dyrt.
- **Egna gränser** är fasta `kr/kWh`.
- **Hybrid** kör trading, och dina gränser vinner vid extrempris.

Elnätets höglastavgift (till exempel vardagar 06–22) läggs på både värme och varmvatten. **Dubbla elmätare:** du kan koppla både **Effektmätare hus** (Tibber Pulse, HomeWizard P1 — negativt värde = export) och **Elmätare värmepump** (Shelly 3EM / Shelly Pro 3EM på F-serie eller inbyggd EM på S-serie). Solöverskottet använder pumpens effekt som anti-ping-pong så en nystartad kompressor inte omedelbart dödar överskottssignalen. Effektvakten visar uppdelningen mellan hus och pump (och markerar när taket hindrar pumpstart), medan verklig pumpenergi lagras som `pump_kwh` och `pump_cost_sek`. Elpatronenergi lagras likadant som mätt `heater_kwh`/`heater_cost_sek` (integrerad från `heater_power`, register 43084) och husförbrukningen som `house_kwh`/`house_cost_sek` när en huselmätare är mappad. Under **Översikt** finns en energiöverblick med fönstren vecka/månad/6 månader/år för elpatron, hus och pump — mätt kWh, kostnad i kronor (beräknad mot aktuellt elpris per dygn) och jämförelse med föregående period. Fönster och kort visas bara där mätning finns; saknas data döljs delen tyst (aldrig 0 som mätvärde) och saknas prisdata visas kWh utan kr. Elpatronen finns också som valbar serie i 24h/7d-diagrammet, och starter/stopp loggas i beslutsloggen. Värme och varmvatten delar **timplanen** (±24 h kring varje timme, där bara tydliga toppar/dalar flyttar kurvan; `14 h`/`7 h`-fönstret används bara som reserv om färre än 12 timmars priser finns). Saknas färska priser blir pristillägget `0`. I Skarp drift fylls det hålet inte med en påhittad priskurva. *Innetemp-tak vid billigt elpris* (på som standard, `0,5 °C`, `0,3 °C` hysteres) spärrar prishöjningar i varmt hus, och *Innetemp-golv vid dyrt elpris* spärrar prissänkningar i svalt hus; båda kräver inomhusstyrning och följer bortalägets sänkta mål och eventuellt mål från Home Assistant (`1.9.60`). Negativa prisoffsetar (dyra timmar) dämpas alltid vid kyla: full sänkning över −5 °C, 60 % vid −10 °C, 20 % vid −15 °C och därunder. Elpatronvakten och inomhusgolvet är fortsatt opt-in (av som standard) — deras GM-trösklar är pumpspecifika.

## Säkerhet, backup och rådgivare

Varje skrivning går genom en gemensam kontroll: bara kända register/semantiskt verifierade mål av rätt typ och anslutningsprofil (`nibegw`, `modbus_tcp`, `myuplink`) tillåts, okänd pumpserie (`custom` + `auto`) på lokala profiler blockerar skrivningar, och alla Nibe-skrivhjälpare kräver obligatorisk skrivkontext (`_WRITE_CTX`) medan bortalägesbrytaren hanteras separat. Skrivfält för klimatsystem `S1`–`S4` kontrollerar systemmarkör (`climate_systems > 1` kräver uttrycklig markör eller verifierat kretsregister, medan `climate_systems = 1` tillåter generiska namn; saknad kontext ger fail-closed blockering). Ett system åt gången (single-writer-skydd så NibePi och NibePilot inte skriver samtidigt), maxsteg per skrivning (standard 1 K), block vid aktivt larm (`45001`, S-seriens `31976`/`1975` eller myUplink `binary_sensor.*_alarm`), och avvisning av Nibes felvärde `-3276.8`. Numeriska skrivningar utanför entitetens `min`/`max` i HA avvisas och loggas (de kläms inte till gränsen), högst 1 K per skrivning, och snäpps till `step` med fail-closed entitetscache (`300 s` giltighet som hämtar om från HA vid miss/utgång och avbryter skrivning om entiteten inte går att läsa), både `unavailable`- och `unknown`-entiteter hoppas över, och enskilda skrivfel isoleras med exponentiell backoff (`120–900 s`) samt HA-feldetaljer (nollställs direkt när konfiguration sparas). Strikt konfigurations- och API-validering avvisar okända nycklar, icke-booleans i quick-modes och värden utanför tillåtna intervall (`HTTP 400`), korrupt eller ogiltig `config.json` säkerhetskopieras som `config.corrupt.<tidsstämpel>.json` med bevarade giltiga värden, och den inbyggda HTTP-servern autentiserar anrop före body-läsning (undantag endast `GET /api/health`) med `Path.relative_to()` och generiska `500`-svar. En kopplad larmgivare som är `unknown` eller `unavailable` pausar också skrivningarna. En aktiv numerisk larmkod kan kvitteras i gränssnittet för pågående händelse och nollställs automatiskt när givaren återgår till OK; nya/andra koder stoppar alltid driften och binära `binary_sensor`-larm kan inte kvitteras. Fälten för Nibes rumsgivarspärr (`47394`/`47402`) ignorerar automatiskt `°C`-temperatursensorer om någon råkat klistra in en rumstermometer där och varnar under *Diagnostik*. Maxsteget gäller bara zoner där kurvan faktiskt ska skrivas. Första steget in i **Skarp drift** sparar pumpens värden. Paus, simulering, omstart och knappen **Återställ pumpens ursprung** passerar centrala `SafetyValidator`, aktiverar aldrig Skarp drift automatiskt, skriver tillbaka den backupen och fortsätter med resten om ett värde misslyckas. Saknas backupen återställs kurvjustering 0, normalt varmvatten, period 20 och värme på. Kurvlutningen skrivs aldrig tillbaka, den ändras ju aldrig. Solöverskott, effektvakt och bortaläge sparas inte tillbaka som nytt grundläge. Vid en delvis lyckad skrivcykel hålls skrivtidsstämpeln tillbaka och nästa cykel försöker igen trots skrivintervallet, så ett enstaka fel inte lämnar pumpen i ett halvt skrivet läge. Tibber-token lagras separat i `tibber_token.json` (behörighet `0600`) i datakatalogen, inte i `config.json`; en befintlig token migreras automatiskt vid första starten och bevaras vid fabriksåterställning. Konfigurationsvarningar vid laddning (rensade mappningar, okända nycklar, ogiltig tidszon m.m.) visas som lista under *Diagnostik*. Skrivvakten (`OffsetGovernor`) håller ett dödband (`0,55 × steg`), hålltid **45/60/75 min** efter *Styrningens tempo* (säkerhetsvakter, ändrad grundförskjutning och bortaläge på/av går förbi hålltiden) och en pendlingsvakt som ställer kurvjusteringen på grundförskjutningen i 6 h vid för många oförklarade vändningar. Ändras kurvjusteringen utanför NibePilot pausas styrningen där i **45 minuter** (`foreign_holds.json`, bevaras över omstart, eller tills värdet är tillbaka) med notis i Home Assistant. **Värmestoppsvakten** (`1.9.54`, på som standard) skickar enbart notis (aldrig skrivning) om pumpen inte värmer på 2 h. Nödtaket är **48 skrivningar / 40 K per dygn** för F-serien och S-betan; **myUplink-betan** har ett rullande tak på **8 skrivningar / 8 K per 6 h** (kurvan står kvar utan återgång till grunden) samt **24 skrivningar / 20 K per dygn**.

Rådgivaren visar anläggningshälsa 0–100, kompressorcykler mot verklig start-GM (`47206`), energiklass, ΔT-varningar (historiskt snitt under värmedrift respektive ögonblicksvärde i realtid) och en skala för vad en grad kostar. Med en kopplad **Elmätare värmepump** räknas mätartäckningen (`pump_power_hours_24h`) separat från övrig telemetri: minst 18 h mätdata ger uppskattad månadskostnad baserad på *24h mätning*, 6–18 h ger *skalad* uppskattning och under 6 h används schablon. Elpatronenergin i rådgivaren är mätt (`heater_power` integrerad över tid); den gamla schablonen (timmar × 3,0 kW) används bara som fallback när elpatronen inte är mappad och markeras då som uppskattning. Priskortet jämför *Pumpens pris vs snitt* med motsvarande prisskillnad (utan att påstå orsakssamband), och summerad extra sparpotential har ett 25 %-tak med notis om överlappning. Elpatronvakten stoppar kurvhöjningar när gradminuterna närmar sig tillsatsstart och det inte är extremkyla.

## Varmvatten

Båda lägena har duschvakt och ett golv på BT7.

1. **VV-AI** lär sig från tapp på BT6 i antingen en gemensam **1-veckorsprofil (`168 h`)** eller separata profiler för **udda och jämn ISO-vecka (`336 h`, `vv_ai_cycle_weeks = 2`)** vid olika vanor varannan vecka (t.ex. skiftarbete, hemmajobb eller barn varannan vecka). Den ignorerar laddning och stilleståndsförlust, kräver en tydlig dal mellan toppar innan en andra daglig laddningstopp planeras, och väljer de billigaste timmarna före varje dusch (standard **1 h** laddfönster, bara *Tillfällig lyx* när planen begär Lyx, och stänger `Period HW → 0` direkt när måltemp är nådd). Tills en hel inlärningscykel (`168 h` respektive `336 h`) har observerats tar VV-AI aldrig över styrningen, utan både realtidsstyrningen och 36h-schemat kör elprisläget (dock högst **Normal**, aldrig Lyx) när prisstyrning (`vv_ai_use_price`) är aktivt (annars Normal), och du kan även samla in VV-AI-data i bakgrunden medan strategin **Fem prisnivåer** styr. Under komfortgolvet (till exempel 42 °C) laddas beredaren direkt. Från 1.9.42 jämförs golvet med ett 10-minuters medel av BT7 och släpper först 1 K över gränsen, så att brus på BT7 inte växlar läget. Efter 3 vändningar inom 2 h väntar byte till mindre värme 60 min.
2. **Fem prisnivåer** sätter Ekonomi, Normal, Lyx (hoppas över till Normal om beredaren redan nått normalstopp) eller **Minimera (period 0)** direkt från elpriset. Minimera skriver både period `0` och **Ekonomi** (`1.9.63`, `#107`), eller bara Ekonomi om periodregistret saknas. Pumpen laddar ändå om tanken går under starttemperaturen för Ekonomi (bekräftat på F1245 och F750), så läget är inget garanterat stopp; laddning trots Minimera loggas en gång per tillfälle. Home Assistant-sensorn `sensor.<prefix>_hotwater_mode` rapporterar `minimise`.

## Fläkt

För frånluft och FLM. Hastighet följer CO₂, fuktökning vid dusch, och sänks vid sträng kyla och låg kompressorfrekvens.

## Långtidshistorik & CSV-export

NibePilot sparar dygnsstatistik i SQLite (`daily_summary`, ~100 KB/år) innan 7-dagars rådata rensas: utetemp (snitt/min/max), borrhål 1 & 2 (KB in/ut snitt och min under drift), ΔT på KB och VB, drifttimmar för värme/varmvatten/elpatron, kompressorstarter, snitt- vs driftviktat elpris samt mätt `pump_kwh` och `pump_cost_sek`, mätt elpatronenergi `heater_kwh`/`heater_cost_sek` och husförbrukning `house_kwh`/`house_cost_sek` (när huselmätare är mappad). Under **Diagnostik & Logg** finns långtidsgrafer (30d / 90d / 1 år / Alla, med *Nu*-linje i alla tidsgrafer från `1.9.62`) och tre CSV-knappar (dygnsdata, 7d rådata och beslutslogg) med UTF-8 BOM för direkt öppning i Excel. Separat effektmätare för annan värmepump (`other_heat_power_sensor`, `1.9.58`) lagras i egna kolumner och räknas aldrig in i NIBE-pumpens el. Under **Översikt** finns en energiöverblick med fönstren vecka/månad/6 månader/år för elpatron, hus och pump — mätt kWh, kostnad i kronor och jämförelse med föregående period (se Elpris ovan).

## Mot NibePi

| | NibePi | NibePilot |
| :--- | :--- | :--- |
| Plattform | Node-RED, MQTT | Home Assistant-tillägg |
| Plejd | Via MQTT | Ingår inte |
| VV-AI, elpris, väder, gradminuter | Ja | Samma grund, plus elpatronvakt |
| Frekvenslås, olja/ved, pool | Ja | Ingår inte |
| Fläkt | Rå procent | Nibes egna fläktsteg |

## Register som auto-upptäckt letar efter

**F-serien (NibeGW / Modbus):**
- Temperaturer: ute `40004`, fram S1 `40008` (F750: `40047`/`40048` BT61/BT62), retur `40012`, beräknad fram `43009`, köldbärare `40015`/`40016`, frånluft `40025`/`40026`, förångare `40020`, varmvatten `40013`/`40014`.
- Drift: gradminuter `43005`, kompressor `43427` eller `43136`, GP1 `43437` (F730/F750: `43181`), GP2 `43439`, tillsats `43084`, prio `43086`, larm `45001`.
- Styrning: kurva `47007`, offset S1/S2 `47011`/`47010`, varmvattenläge `47041`, tillfällig lyx `48132`, period `47134`. Läser driftläge `47137` och Tillåt värme `47371` (skrivs inte).

**S-serien (Modbus TCP):** ute `30002` BT1, `30006` BT2 (samt `31691` EB100-BT2), `30008` BT3, `30009`/`30010` BT7/BT6, `30011`/`30012` BT10/BT11, `31029` prio, `31976` larm, `40012` gradminuter, `40027` kurva S1, `40031` offset S1, `40057` VV-behov, `40698` mer varmvatten (källa: yozik04/nibe, samma filer som Home Assistant använder). Som standard är S-serien och myUplink endast övervakning; med frivillig **S-beta** (Modbus TCP) eller **myUplink-beta** styrs enbart kurvjustering S1 (varmvatten visas som *Styrs av pumpen*). Via myUplink matchas parameternamn (inkl. S1256 `degree_minutes_40012` med enheten `DM`).

Den exakta listan med Home Assistant-namn för NibeGW står i [DOCS.md](../nibepilot/DOCS.md).
