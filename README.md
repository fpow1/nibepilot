# NibePilot – Smart Värmepumpsstyrning för Home Assistant

**NibePilot** är ett fristående, tvåspråkigt (**Svenska / English**) tillägg (*Add-on*) för Home Assistant som samlar alla centrala styralgoritmer och grafer från moderniserade **NibePi** (`fnordpojk`) – men **helt utan Node-RED, MQTT eller Plejd**, och med ett modernt grafiskt gränssnitt direkt i Home Assistants sidomeny via **Ingress**.

Tillägget fungerar med alla Nibe-värmepumpar som är kopplade till Home Assistant (t.ex. via HA:s inbyggda **Nibe Heat Pump**-integration med *NibeGW* över UDP, *Modbus TCP* för S-serien, eller *myUplink*).

## Skärmdumpar

| Översikt – Realtidsflöde & 24h drift | Värmekurva, Snabblägen & Elpatronvakt |
| :---: | :---: |
| ![Översikt](screenshots/01_oversikt.png) | ![Värmekurva](screenshots/02_varmekurva.png) |

| Inomhusreglering & Inomhusgraf | Elpris & 36h framåtplanering |
| :---: | :---: |
| ![Inomhusreglering](screenshots/03_inomhus.png) | ![Elpris](screenshots/04_elpris.png) |

| Kombinerad VV-AI (7 dagkort + 5-seriers veckograf) |
| :---: |
| ![VV-AI](screenshots/05_varmvatten_vvai.png) |

---

## Innehåll
1. [Snabböversikt & Säkerhetsprinciper](#1-snabböversikt--säkerhetsprinciper)
2. [Stödda Värmepumpar & Dynamiska Vyer](#2-stödda-värmepumpar--dynamiska-vyer)
3. [Alla Moduler & Exakta Beräkningskalkyler](#3-alla-moduler--exakta-beräkningskalkyler)
4. [Skillnader mot klassiska NibePi](#4-skillnader-mot-klassiska-nibepi)
5. [Nibe-register som upptäcks automatiskt](#5-nibe-register-som-upptäcks-automatiskt)
6. [Installation i Home Assistant](#6-installation-i-home-assistant)
7. [Lokal provkörning (Utvecklings-/Demoläge)](#7-lokal-provkörning-utvecklings-demoläge)

---

## 1. Snabböversikt & Säkerhetsprinciper

* **Allt avstängt vid nyinstallation:** Vid första start är **samtliga styrmoduler avstängda (`AV`)** och systemet står i **Simuleringsläge (Torrkörning)**. Du ser alla realtidsflöden, pumphastigheter och grafer direkt och slår själv på en funktion i taget.
* **Direktreglage på startsidan med live-kurvgraf:** Justera **Värmekurva (`47007`)**, **Kurvavvikelse/Förskjutning (`47011`)**, **Stopp av värme / Sommargräns (`47375`)**, **Stopp av tillsats (`47376`)** och **Extra Varmvatten nu (`48132`)** direkt med taktila `−`/`+`-reglage bredvid en interaktiv värmekurvegraf (`+22 °C` till `-25 °C`).
* **Kaskadstyrda huvudbrytare:** Slår du av en huvudfunktion (t.ex. *Väderprognos* eller *Varmvatten*) stängs och låses automatiskt alla dess underknappar.
* **Inbyggda nybörjarförklaringar & Apple-inspirerat gränssnitt:** Frostat glas, segmenterad grafväljare (noll scrolltrötthet på startsidan), ljust/mörkt tema och pedagogiska `?`-popuprutor när du slår på eller av en funktion.
* **Noll externa paketberoenden:** Backend körs på 100 % ren Python 3.9+ standardbibliotek (`asyncio`, `sqlite3`, `urllib`, `json`) och frontend på ren HTML5/SVG/Canvas – tillägget bygger på några sekunder på både Raspberry Pi (`aarch64`/`armv7`) och NUC/x86 (`amd64`) utan risk för paketkonflikter eller `npm audit`-larm.

---

## 2. Stödda Värmepumpar & Dynamiska Vyer

I startguiden väljer du din anläggningsprofil, varpå både flödesschemat på startsidan, inställningsflikarna och entitetslistan anpassas dynamiskt (irrelevanta fält döljs helt):

* **Pumptyp:**
  * **Bergvärme / Jordvärme** (t.ex. F1145, F1245, F1155, F1255, S1155, S1255 + valfri FLM-frånluftsmodul) – visar borrhål/kollektor i genomskärning, `KB In (BT10)`, `KB Ut (BT11)`, `KB ΔT` och **GP2 köldbärarpump (`%`)**.
  * **Frånluftsvärmepump** (t.ex. F370, F470, F730, F750, S735) – visar frånlufts-/avluftskanal med roterande fläkt och aktiverar fliken *Ventilation / Fläkt*.
  * **Luft / Vatten** (t.ex. F2040, F2120, S2125 + VVM/SMO) – visar Nibe-utedel med fläkt och förångartemperatur (`BT16`).
* **Kompressortyp:**
  * **On/Off (Fast varvtal):** t.ex. F1145, F1245, F370, F470 – läser kompressorstatus (`43427` PÅ/AV) samt pumphastigheterna **GP1 (`%`)** och **GP2 (`%`)** och döljer alla Hz-fält.
  * **Inverter (Frekvensstyrd Hz):** t.ex. F1155, F1255, F730, F750, S-serien – visar kompressorfrekvens i `Hz` (`43136`) samt `GP1`/`GP2 (%)`.
* **Värmesystem i huset:**
  * **Radiatorer / Element**, **Golvvärme** eller **Kombination (båda)** – ritar motsvarande värmeavgivare i flödesschemat och stödjer dynamiskt **1 till 4 klimatsystem (`S1`–`S4`)** samt valfri **Virtuell RMU-40** (`10060–10360` eller NibeGW UDP).
* **Snabblägen med ett klick:** **Sommarläge** (endast varmvatten via reg. `47371` / GM-spärr) och **Bortaläge / Semester** direkt från Översikt eller *Värmekurva & Läge*.

---

## 3. Alla Moduler & Exakta Beräkningskalkyler

### A. Inomhusreglering & Gradminuter (`indoor`)
* **Kurvjustering med 15-minuters utjämning:** Beräknar kurvbidrag utifrån ett 15-minuters glidande medelvärde på vald rumsgivare i Home Assistant (så korta kallras från t.ex. en öppen ytterdörr inte triggar onödiga kompressorstarter):
  $$\Delta_{\text{inne}} = (T_{\text{mål}} - T_{\text{inne}}) \cdot \text{förstärkning}$$
  med inställbar dödzon (t.ex. `±0.2 °C`) och automatisk sänkning vid *Bortaläge*.
* **Gradminuts-broms (`dm_brake`):** Om innetemperaturen överstiger målet med `dm_slow_diff_c` (standard `+0.4 °C`) och gradminuterna sjunkit djupt, lyfts gradminuterna tillbaka till kompressorns startnivå (standard `-60 GM`) så den inte gasar på i onödan.
* **Gradminuts-stopp / reset (`dm_reset`):** Vid kraftigare övertemperatur, t.ex. vid braskamin eller vårsol (`+0.8 °C` över mål), sätts gradminuterna till **`+100 GM`** (precis som i NibePi `lib/indoor.js`) så kompressorn stannar direkt och tar paus.

### B. Väderprognosstyrning (`weather`)
Hämtar prognos antingen från SMHI/Open-Meteo (via husets koordinater, helt utan API-nyckel, inklusive exakt solinstrålning i `W/m²`) eller från valfri `weather.*`-entitet i Home Assistant.
* **Lokal givarkalibrering (`forecast_adjust`):** Kalibrerar prognosens temperaturkurva mot din faktiska utegivare (`BT1`) just nu så lokala mikroklimatavvikelser elimineras.
* **Nibes exakta värmekurvefysik:** Omvandlar prognostiserad temperaturändring till rätt antal steg på Nibes kurvförskjutning utifrån din inställda värmekurva (`47007`):
  $$\text{kurvfaktor} = \frac{\text{kurva} \cdot 1.2 / 10}{(\text{kurva} / 10) + 1}$$
* **Köldeffekt vid blåst (Wind Chill):** Beräknar upplevd nedkylning på huset med samma meteorologiska formel som NibePi (`lib/weather.js`):
  $$T_{\text{köldeffekt}} = 13.12 + 0.6215 \cdot T - 13.956 \cdot v^{0.16} + 0.48669 \cdot T \cdot v^{0.16}$$
* **Solkompensation:** Sänker kurvan proaktivt vid stark solinstrålning (`W/m²`) under dagtid.

### C. Elprisoptimering, Egna Prisgränser, Elnätstariff & Effektvakt (`price`)
Läser **både 15-minuters kvartspris och 60-minuters timpris** från Home Assistant (Nord Pool, Tibber, Energi Data Service), **direkt via Tibber API (valfri token)** eller hämtar gratis spotpris direkt (`elprisetjustnu.se` för `SE1–SE4`).
* **Tre valbara prismodeller:**
  * **Smart Trading-algoritm (`price_trading.py`):** Identifierar automatiskt dygnets billigaste prisdalar och dyraste pristoppar i 5 nivåer (`VERY_CHEAP` → `VERY_EXPENSIVE`).
  * **Egna fasta prisgränser (`kr/kWh`):** Ställ själv in exakt vad du tycker är *Mycket billigt*, *Billigt*, *Dyrt* och *Mycket dyrt*.
  * **Kombinerad (Hybrid):** Kör Trading-algoritmen men låter dina egna fasta `kr/kWh`-gränser alltid slå igenom vid extrempriser.
* **Elnätstariff (Höglast / Låglast):** Lägg in ditt elnätsbolags extra höglastavgift (`kr/kWh`, t.ex. vardagar `06–22`) så både värmeoptimering och VV-AI räknar på riktiga totalpriset inkl. elnät.
* **⚡ Effektvakt / Effekttariff-skydd:** Koppla valfri effektmätare i HA (**Tibber Pulse**, **HomeWizard P1**, **Shelly 3EM** m.fl. – hanterar både `W` och `kW`). När husets totala effekt når ditt effekttak (`kW`) under valda timmar spärras kurvhöjningar, kurvan sänks tillfälligt och varmvattenladdning pausas tills effekttoppen passerat.
* **Separata tidshorisonter & skydd mot utgångna priser:** Kör egen analyslängd för **Värme** (standard `14 h`) och **Varmvatten** (standard `7 h`) och återgår automatiskt till `0.0` om elprissensorn inte fått aktuella priser.

### D. Central Säkerhetsmotor, Failsafe, Rådgivare & Smart Elpatronvakt (`safety` / `advisor`)
* **Central säkerhetsmotor (`safety_validator.py`) & Single-writer-skydd:** Alla skrivningar passerar en gemensam server-side validering med register-whitelist, **Single-writer-skydd** (så t.ex. NibePi och NibePilot aldrig kan skriva samtidigt), valfri max kurvförändring per skrivning (`±1 K`), larmblockering (`45001`), föråldrad givarspärr, `-3276.8`-filter samt strukturerad simuleringsjämförelse.
* **Skarp 0.55-hysteres med direkt återgång till grundkurva:** Förhindrar onödig pendling men släpper direkt tillbaka till din grundkurva när styrmodulerna återgår till `0.0`.
* **Failsafe vid Paus / Simulering / Omstart (`SIGTERM`):** Återställer automatiskt pannan till grundkurva, normalt varmvatten (`47041`), oblockerad VV-period (`47134` = `20 min`) och värme PÅ (`47371`).
* **✨ Rådgivare & Besparing (`advisor.py`):** Egen flik med **Anläggningshälsa (0–100)**, cykelbaserad kompressorrådgivare som läser din verkliga **Start-GM (`47206`)** och skiljer på värme- vs varmvattenstarter, värmedrifts-exklusivt median-ΔT, husprofil (oberoende Energiklass `A–G`, stomme, antal plan, `m²`), besparingsberäkning samt interaktiv *"Vad kostar 1 grad?"*-skala.
* **Smart Elpatronvakt:** Om gradminuterna närmar sig tillsatsstart (t.ex. `-400 + 90 = -310 GM`) och det inte är extremkyla ute spärras alla *positiva* kurvhöjningar från elpris/prognos så dyra elpatronen aldrig triggas av misstag.

> 📖 **Setup-manual för Nibe Heat Pump / NibeGW:** Se [nibepilot/DOCS.md](nibepilot/DOCS.md)  
> 📋 **Fullständig versionshistorik:** Se [nibepilot/CHANGELOG.md](nibepilot/CHANGELOG.md)

### E. Smart Varmvatten & 168-timmars VV-AI (`hotwater` / `vv_ai.py`)
Du kan välja mellan två strategier (båda med **Duschvakt Auto-Lyx** och **lägsta komfortgolv på BT7**):
1. **VV-AI (portad från `fnordpojk`:s `lib/vvai.js`):**
   * **168h självlärande profil (Mån–Sön):** Mäter verkliga tapp på laddgivaren `BT6` och bokför tappet på den timme där flest grader faktiskt drogs (`steepest hour`).
   * **Laddningsspärr & avsvalningsfilter:** Ignorerar `BT6` under pågående varmvattenladdning (`prio = 20` + 10 min lugningstid) och förkastar långsam stilleståndsförlust (`< 1.2 °C/h`), med daglig exponentiell avklingning (`decay`) på timmar utan uttag.
   * **1 eller 2 duschtoppar per dygn (`02:00–02:00`):** Klassar dygnet i *Ekonomi*, *Normal* eller *Lyx* och väljer automatiskt **de 2 sammanhängande billigaste elpristimmarna** i sökfönstret (standard `7 h`) före varje duschtopp. När `BT7` nått måltemperaturen stängs fönstret.
   * **Prio 1 Komfortgolv:** Sjunker `BT7` under `min_comfort_temp_c` (t.ex. `42 °C`) laddas beredaren omedelbart upp till `min + 4 °C`.
2. **5-stegs Elprisnivåer:** Styr varmvattenläget (`Stopp/Vila`, `Ekonomi`, `Normal`, `Lyx`) direkt efter elprisnivåerna `VERY_CHEAP` → `VERY_EXPENSIVE`.

### F. Ventilation / Fläktstyrning (`fan` – för Frånluft eller FLM)
Styr fläkthastighet på **CO₂-halt (ppm)**, **luftfuktighet / snabb fuktökning vid dusch** (med eftergångstid) samt sänkt fläkt vid sträng kyla och låg kompressorfrekvens.

---

## 4. Skillnader mot klassiska NibePi

| Område | Klassiska NibePi (`fnordpojk`) | NibePilot (Home Assistant Add-on) |
| :--- | :--- | :--- |
| **Plattform & Beroenden** | Node-RED + MQTT + egen Docker/Pi | Direkt Home Assistant Add-on via `SUPERVISOR_TOKEN` (0 MQTT, 0 Node-RED) |
| **Plejd-integration** | Inbyggd via MQTT | Borttagen (sköts redan bättre av HA självt) |
| **VV-AI (168h självlärning)** | Ja (`lib/vvai.js`) | **Ja – identisk tapp-, spärr-, decay- och 2-timmars prislogik** |
| **Elpris-trading & 15-min pris** | Ja (`lib/price-trading.js`) | **Ja – samma 5-nivåers trading med separat Värme- & VV-horisont** |
| **Prognosformel & Köldeffekt** | Ja (`lib/weather.js`) | **Ja – samma Nibe-kurvformel, givarkalibrering & vindköldeffekt** |
| **Gradminutsbroms & +100-stopp** | Ja (`lib/indoor.js`) | **Ja – plus vår nya Smarta Elpatronvakt vid prisbuffring** |
| **Frekvenslåsning (`lockFreq`)** | Fanns i elprismodulen | **Medvetet utelämnad** (undviker EEPROM-slitage och resonansrisker) |
| **Olje-/vedtillsats & Pool** | Fanns i `price.js` | **Medvetet utelämnade** för ett renare gränssnitt |
| **Fläktstyrning (Frånluft)** | Styrde rå fläkt-% mot `BS1`-luftflöde | Styr Nibes inbyggda fläktsteg via CO₂, fukt/duschboost & kyla via HA |

---

## 5. Nibe-register som upptäcks automatiskt

Klickar du på **Sök & fyll i Nibe-entiteter automatiskt** matchas bl.a. följande standardregister från Home Assistants Nibe-integration:

* **Temperaturer:** `40004` / `30001` Ute (`BT1`), `40008` / `30005` Fram S1 (`BT2`), `40012` Retur (`BT3`), `43009` Beräknad framledning, `40015`/`40016` Köldbärare in/ut (`BT10`/`BT11`), `40025`/`40026` Frånluft/Avluft (`BT20`/`BT21`), `40020` Förångare (`BT16`), `40013`/`40014` Varmvatten topp/laddning (`BT7`/`BT6`).
* **Drift & Pumpar:** `43005` Gradminuter, `43427` Kompressorstatus On/Off (`EP14`), `43136` Kompressorfrekvens (`Hz`), `43437` **GP1** Värmebärarpump (`%`), `43439` **GP2** Köldbärarpump (`%`), `43084` Tillsatseffekt (`kW`), `43086` Prioritet/Växelventil.
* **Styrregister:** `47007` Värmekurva, `47011` / `47010` Kurvjustering S1/S2, `47041` Varmvattenläge, `48132` Tillfällig Lyx (`startHW`), `47134` Periodtid VV (`hw_period`), `47047–47049` Stopptemp Lyx/Normal/Ekonomi, `47260` Fläkthastighet.

---

## 6. Installation i Home Assistant

1. I Home Assistant: gå till **Inställningar → Tillägg → Tilläggsbutik → `⋮` (uppe till höger) → Arkiv (Repositories)**.
2. Klistra in `https://github.com/fpow1/nibepilot` och klicka **Lägg till**.
3. Klicka på **NibePilot → Installera**, slå på **Visa i sidopanelen** och klicka **Starta**.

---

## 7. Lokal provkörning (Utvecklings-/Demoläge)

Vill du testa gränssnittet och kalkylerna direkt på din egen dator utan att vara ansluten till Home Assistant startar automatiskt en inbyggd Nibe-simulator:

```bash
cd nibepilot
python3 -m backend.main
```

Öppna sedan `http://localhost:8099` i din webbläsare. Vill du köra alla automatiska enhetstester:

```bash
python3 -m unittest discover -s tests -v
```
