# NibePilot – Dokumentation / Documentation

Fullständig manual: [docs/manual.md](https://github.com/fpow1/nibepilot/blob/main/docs/manual.md) · Anslutning: [docs/anslutning.md](https://github.com/fpow1/nibepilot/blob/main/docs/anslutning.md) · Modeller och register: [docs/modellmatris.md](https://github.com/fpow1/nibepilot/blob/main/docs/modellmatris.md) · Felrapporter: [GitHub Issues](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml)

## Svenska

> **Beta under utveckling.** Byggd för och testad på en F1245 (bergvärme). Andra modeller bygger på användarnas återkoppling.

### Vad kan styras?

| Anslutning | NibePilot kan |
| :--- | :--- |
| **NibeGW / MODBUS 40** (F-serien) | Övervaka och styra kurvjustering och varmvattenläge |
| **Modbus TCP** (S-serien) | Övervaka. Kurvjustering S1 (40031) som beta du själv slår på |
| **myUplink** | Övervaka. NibePilot kollar om myUplink tar emot kurvjustering S1 för din pump; går det slår ett klick på betan. Annars rekommenderas Modbus TCP (S) eller NibeGW (F) |

*Simulering fungerar för alla anslutningar utan beta. För att styra: NibeGW behöver ingen beta, Modbus TCP behöver S-betan och myUplink behöver myUplink-betan, och sedan Skarp drift.*

Automatiken ändrar aldrig kurvlutning, stopptemperaturer, min/max framledning eller gradminuter. Värden utanför gränserna avvisas, varje ändring är högst 1 K och kontrolleras mot pumpen efteråt. Kurvlutning, stopptemperaturer och min/max framledning kan du ändra själv under *Värmekurva & Läge* (F-serien via NibeGW, Skarp drift), med bekräftelse och logg. Gradminuter skrivs aldrig.

### Vilken anslutning ska jag välja?

Kort svar: **F-pump med NibeGW/MODBUS 40 om du kan, S-pump med Modbus TCP, myUplink bara om inget lokalt går.** NibeGW och Modbus TCP är lokala (snabba, fungerar utan internet och utan abonnemang). myUplink går via Nibes moln, uppdateras långsammare och skrivningar kan kräva myUplink Premium.

| Din pump | Rekommenderat | Integration i Home Assistant | Varför |
| :--- | :--- | :--- | :--- |
| F-serien med RS-485 (F1145/F1245/F1345/F1355, F1155/F1255, F370/F470, F730/F750, VVM 225–500, SMO 20/40) | **NibeGW / MODBUS 40** | [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/), läge *NibeGW* (ESP32/ESPHome-gateway) eller *RCU/seriell* | Enda sättet där NibePilot styr fullt utan beta. Kräver en liten gateway på pumpens RS-485-buss och att MODBUS 40 aktiveras i pumpen |
| S-serien (S1155/S1255, S1156/S1256, S735, VVM S320/S325, SMO S40) | **Modbus TCP** | Samma integration, läge *Modbus* (`tcp://pumpens-ip`). Slå på i pumpen: meny `7.5.9` (NIBE M12676), port `502` | Lokalt, inget abonnemang, ingen extra hårdvara. Styrning via S-betan (bara kurvjustering S1) |
| F eller S där du inte kan eller vill koppla lokalt | **myUplink** | [myUplink](https://www.home-assistant.io/integrations/myuplink/) (Home Assistants egen) | Ingen hårdvara, men molnberoende och fördröjning på 1–2 minuter. Styrning bara med myUplink-betan |
| Äldre F-pumpar utan RS-485/nätverk (t.ex. F1226) | Stöds inte ännu | [ha-nibe-service-usb](https://github.com/tumik/ha-nibe-service-usb) finns som eget projekt (USB-serviceporten) | Andra entitetsnamn och ingen register-ID. NibePilot har inte kartlagt den |

Andra integrationer, som den egna myUplink-integrationen [jaroschek/home-assistant-myuplink](https://github.com/jaroschek/home-assistant-myuplink), namnger entiteterna på sitt eget sätt. NibePilot är byggd för Home Assistants inbyggda myUplink-integration. Med en annan integration kan auto-upptäckten missa entiteter, och då väljer du dem själv i listan. [nibe-heatpump-card](https://github.com/supersonical/nibe-heatpump-card) är bara ett visningskort och använder samma S-register som NibePilot (`30002`, `30006`, `30008`, `30009`, `30010`, `31029`, `31047`, `40027`).

### Vilka pumpar är kartlagda, och på vilken dokumentation?

NibePilot kopplar varje funktion till ett **registernummer** som finns i en namngiven källa. Där ingen källa finns lämnas fältet tomt och du väljer själv; ett skrivmål utan verifierat register blockeras alltid.

**Källor:**

- **A. yozik04/nibe 2.27.0** – registerfilerna som Home Assistants Nibe Heat Pump-integration själv använder (en fil per modellfamilj). Samma nummer som blir slutet på entitets-ID:t i Home Assistant.
- **B. NIBE:s egna dokument** – *MODBUS 40 installatörsmanual* (F-serien, RS-485), *Modbus TCP/IP for S-series* (M12676, meny `7.5.9`, port `502`), NIBE:s S-seriens Modbus-registerlista (larm, avfrostning) och *NIBE Alarm List* (larm 183, 221, 228).
- **C. Riktiga användare** – registerexport eller entitetslista från en pump i drift.

| Modell i NibePilot | Anslutning | Registerfil (källa A) | NIBE-dokument (B) | Bekräftad på riktig pump (C) |
| :--- | :--- | :--- | :--- | :--- |
| F1245 | NibeGW | `f1145_f1245_f1345_f1355` | MODBUS 40 | **Ja**, utvecklarens egen pump i Skarp drift (läsning och styrning) |
| F1145, F1345, F1355 | NibeGW | `f1145_f1245_f1345_f1355` | MODBUS 40 | Nej, samma registerfil som F1245 |
| F1155, F1255 | NibeGW | `f1155_f1255` | MODBUS 40 | Nej, bara dokumentation |
| F370, F470 | NibeGW | `f370_f372_f470` | MODBUS 40 | Delvis: en F370-användare (läsning, BT16) |
| F730, F750 | NibeGW | `f730_f750` | MODBUS 40 | **F750:** Ja, bekräftat av användare i Skarp drift (läsning, kurvstyrning, VV Minimera, bortaläge). F730: bara dokumentation |
| F2040/F2050/F2120 + VVM, SMO 20/40 | NibeGW | `vvm225_vvm310_vvm320_vvm325_vvm500`, `smo40` | MODBUS 40 | Nej via NibeGW. En F2120-användare kör via myUplink (läsning) |
| S1155, S1255 | Modbus TCP | `s1155_s1255` | M12676 + registerlista | Nej, bara dokumentation |
| S1156, S1256 | Modbus TCP / myUplink | `s1156_s1256` | M12676 + registerlista | Delvis: entitetslista från en S1256-användare |
| S735 | Modbus TCP / myUplink | `s735` | M12676 + registerlista | Delvis: en S735-användare via myUplink (läsning, larm/avfrostning, myUplink-beta) |
| VVM S320/S325 (F2050/S2125) | Modbus TCP | `vvms320_vvms325` | M12676 + registerlista | **Ja** för registren: registerexport från en VVM S325-användare (gradminuter `40012`, kurva `40027`, offset `40031`) |
| SMO S40 | Modbus TCP | `smos40` | M12676 + registerlista | Nej, bara dokumentation |
| Alla via myUplink | myUplink | Namn i klartext, inte registerfiler | – | Delvis (S735, F2120, S1256). Namnen kan skilja mellan pumpar och språk |

*Bekräftad* betyder att någon har kört pumpen med NibePilot och sett rätt värden. *Bara dokumentation* betyder att registren kommer från källa A och B men att ingen har testat. Kör du en sådan pump: låt NibePilot gå i Simulering, jämför värdena med pumpens display och [rapportera](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml) vad du ser, så flyttas modellen till *bekräftad*. Alla register per modell: [modellmatris.md](https://github.com/fpow1/nibepilot/blob/main/docs/modellmatris.md).

### Driftläge: Auto rekommenderas

Låt pumpen stå i driftläge **Auto** (meny 4.2 på F-serien). Då stoppar pumpen själv värmen vid stopptemperaturen för värme. NibePilot har därför inget eget Sommarläge längre, och värmespärren (`47371`) verkar enligt NIBE bara i **Manuellt**. Koppla `Operational mode` (`47137`) så visar NibePilot läget. Det läses bara och skrivs aldrig.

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
| `Period HW` | `number.period_hw_47134` | Minimera (period 0 + Ekonomi) vid högt elpris (inget garanterat stopp) | **Skriver** |
| `Allow Heating` | `switch.allow_heating_47371` | Tillåt värme (valfri, stängs aldrig av) | Läser |
| `Stop Temperature Heating` | `number.stop_temperature_heating_47375` | Visas. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Stop Temperature Additive` | `number.stop_temperature_additive_47376` | Visas. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Min Supply System 1` | `number.min_supply_system_1_47015` | Min framledning S1. Visas. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Max Supply System 1` | `number.max_supply_system_1_47019` | Max framledning S1. Visas. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `DM start heating` (valfri) | `number.dm_start_heating_47206` | Rådgivaren | Läser |

Beroende på pump: inverter `Compressor Frequency, Actual` (`43136`), frånluft/FLM `BT20`/`BT21` (`40025`/`40026`), luft/vatten `EB100-BT16` (`40020`), fler klimatsystem framledning och kurvjustering för S2–S4. För S-serien och myUplink, se [manualen](https://github.com/fpow1/nibepilot/blob/main/docs/manual.md).

### Säkerhet i korthet

- **Simulering som standard.** Inget skrivs förrän du slår på Skarp drift.
- **Backup.** Första gången du slår på Skarp drift sparas pumpens värden. Paus, simulering och *Återställ pumpens ursprung* lägger tillbaka dem. Vid omstart eller uppdatering av tillägget skrivs grundförskjutningen tillbaka.
- **Larm pausar.** Ett aktivt larm, eller en larmgivare som inte svarar, stoppar all styrning.
- **Inga påhittade värden.** Saknas elpris eller väder i Skarp drift blir justeringen 0. Saknad mätning visas som lucka, aldrig som 0.
- **Ett system i taget.** Kör du NibePi, stäng av dess reglering innan Skarp drift. Etiketten högst upp visar vem som styr, och ändras kurvjusteringen utanför NibePilot pausar den där i 45 minuter (eller tills värdet är tillbaka) och skickar en avisering i Home Assistant.
- **Kontroll, skrivvakt och tak.** Varje skrivning jämförs med pumpens värde efteråt. Tar pumpen inte värdet pausas skrivningar dit i 30 minuter. Elpriset följer en timplan där bara tydliga toppar och dalar flyttar kurvjusteringen, och ett nytt mål godtas först efter hålltiden (45/60/75 min efter *Styrningens tempo*; Auto väljer efter pumptyp). Vänder kurvjusteringen fram och tillbaka utan planerat skäl ställer pendlingsvakten den på grundförskjutningen i 6 h och skickar en notis. Nödtaket är 48 skrivningar eller 40 K per dygn för F och S-betan; myUplink-betan har dessutom ett rullande tak på 8 skrivningar / 8 K per 6 h (kurvan står kvar tills fönstret släpper) och 24 skrivningar / 20 K per dygn. När dygnstaket nås ställs kurvjusteringen en gång tillbaka till grundförskjutningen, en notis visas i Home Assistant och sedan ändras inget mer förrän kl. 00:00.
- **Varmvatten Minimera (period 0).** Läget sätter *VV Periodtid* (`47134`) till `0` och varmvattenläget på **Ekonomi**, så att pumpen lägger så lite tid som möjligt på varmvatten. Pumpen laddar ändå om tanken går under starttemperaturen för Ekonomi (bekräftat på F1245 och F750), så det är inget garanterat stopp. Vill du undvika laddning under dyra timmar: sänk starttemperaturen för Ekonomi i pumpen.
- **Vakthund.** Är det mer än 1,5 °C kallare inne än målet sänks kurvan aldrig för att spara pengar.
- **Hälsokoll.** Med kompressorloggen kopplad (F-serien via NibeGW) visar Rådgivning starter per dag, minuter per start och hetgastrenden. Bara läsning.
- **Rapport.** Varje måndag kl. 08 (eller den 1:a i månaden) kommer en avisering i Home Assistant med mätt energi först och periodens siffror (minst 5 hela dygn för vecka, 7 för månad). *Av*, *Varje vecka*, *Varje månad*, förhandsgranskning, nästa rapport och *Skicka nu* under *Diagnostik och logg*, där beslutsloggen sparas i 35 dygn med utfällbara detaljer.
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

**Get started:** connect the pump in Home Assistant with [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) or [myUplink](https://www.home-assistant.io/integrations/myuplink/), enable the entities in the table above (the *Skriver* rows are the only ones NibePilot writes: curve offset S1, hot water mode, temporary lux and HW period; *Allow Heating* is read-only), start the add-on, open it from the sidebar and follow the wizard. Stay in **Simulation** and read the decision log before switching on **Active control**.

**Safety:** simulation by default; pump settings are backed up the first time you go active and restored on pause or simulation; an active or unresponsive alarm stops all control; no made-up prices or weather in active control; run only one controlling system at a time (switch off NibePi's regulation first); a badge shows who controls and changes made outside NibePilot pause it for 45 minutes (or until the value is back) and send a Home Assistant notification; every write is verified, with emergency daily caps (48 writes / 40 K for F and S beta; myUplink beta also has a rolling 6 h cap of 8 writes / 8 K and 24 writes / 20 K per day); *Minimise (period 0 + Economy)* is not a guaranteed hot-water stop below Economy's start temperature; a house watchdog never lowers the curve on a cold house; *Download diagnostics* gives a file for bug reports without token or exact position.

**Bugs:** [GitHub Issues](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml) with pump model, connection, version and the log from *Diagnostics & log*.
