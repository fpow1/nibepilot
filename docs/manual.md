# Manual: koppla in pumpen och husets enheter

> **Beta under utveckling.** Byggd för och testad på en F1245 (bergvärme). Hittar du fel: [rapportera på GitHub](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml) med pumpmodell, anslutning, version och loggen.

NibePilot läser och skriver **entiteter som redan finns i Home Assistant**. Den hämtar inte data från Nibe eller myUplink på egen hand. Ordningen är därför alltid densamma: först integrationen i Home Assistant, sedan startguiden i NibePilot.

Kort översikt av de tre sätten: [anslutning.md](anslutning.md). Modellmatris, registerkällor och verifieringsnivå: [modellmatris.md](modellmatris.md). NibeGW-listan visas även under **Dokumentation** på tillägget i Home Assistant.

## 1. Välj hur pumpen redan är kopplad

| Du har | Välj i startguiden |
| :--- | :--- |
| NibeGW / MODBUS 40 / RCU (F-serie RS-485) via [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) | **NibeGW / MODBUS40 (F-serie)** |
| Modbus TCP (S-serie lokalt via nätverk) via [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) | **Modbus TCP (S-serie)** |
| [myUplink](https://www.home-assistant.io/integrations/myuplink/) (moln) | **myUplink** |
| Osäker *(kräver att modell/serie kan bekräftas innan Skarp drift tillåts)* | **Auto** |

**Vad NibePilot kan göra beror på anslutningen:**

| Anslutning | Simulering | För att NibePilot ska styra |
| :--- | :--- | :--- |
| NibeGW / MODBUS 40 (F-serien) | Ja | **Ingen beta.** Välj Skarp drift. Styr kurvjustering och varmvattenläge |
| Modbus TCP (S-serien) | Ja | Slå på **S-betan** (*Testa styrning via Modbus TCP*) och välj Skarp drift. Bara kurvjustering S1 (40031) |
| myUplink (F- och S-serien) | Ja | NibePilot kollar om myUplink tar emot kurvjustering S1 för din pump (beror på modell, tillverkare och ibland abonnemang). Går det: ett klick slår på **myUplink-betan**, välj sedan Skarp drift. Går det inte: välj Modbus TCP (S) eller NibeGW (F). Se [anslutning.md](anslutning.md#myuplink) |

**Simulering** fungerar för alla pumpar och anslutningar utan beta: NibePilot skriver i loggen vad den skulle ha gjort, men inget skickas till pumpen. Betan och Skarp drift behövs bara för att faktiskt styra. Appen visar bara den beta som hör till din anslutning.

**Driftläge: Auto rekommenderas.** Låt pumpen stå i driftläge **Auto** (meny 4.2 på F-serien). Då stoppar pumpen själv värmen när det är varmt ute (stopptemperatur för värme, normalt 17 °C), och NibePilot styr via kurvjusteringen. NibePilot har därför inget eget Sommarläge längre (borttaget i 1.9.22): värmespärren `47371` verkar enligt NIBE bara i driftläge Manuellt. Kör du Manuellt visar NibePilot ett tips om att byta till Auto. Koppla `Operational mode` (`47137`) så visar NibePilot vilket läge pumpen står i. Den läses bara, och skrivs aldrig.

Automatiken ändrar aldrig kurvlutning, stopptemperaturer, min/max framledning eller gradminuter. Dem kan du ändra själv, se *Ändra pumpens inställningar* nedan. Gradminuter skrivs aldrig. NibeGW och Modbus beskrivs här nedanför.

## Vilken anslutning ska jag välja?

Kort svar: **F-pump med NibeGW/MODBUS 40 om du kan, S-pump med Modbus TCP, myUplink bara om inget lokalt går.** NibeGW och Modbus TCP är lokala (snabba, fungerar utan internet och utan abonnemang). myUplink går via Nibes moln, uppdateras långsammare och skrivningar kan kräva myUplink Premium.

| Din pump | Rekommenderat | Integration i Home Assistant | Varför |
| :--- | :--- | :--- | :--- |
| F-serien med RS-485 (F1145/F1245/F1345/F1355, F1155/F1255, F370/F470, F730/F750, VVM 225–500, SMO 20/40) | **NibeGW / MODBUS 40** | [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/), läge *NibeGW* (ESP32/ESPHome-gateway) eller *RCU/seriell* | Enda sättet där NibePilot styr fullt utan beta. Kräver en liten gateway på pumpens RS-485-buss och att MODBUS 40 aktiveras i pumpen |
| S-serien (S1155/S1255, S1156/S1256, S735, VVM S320/S325, SMO S40) | **Modbus TCP** | Samma integration, läge *Modbus* (`tcp://pumpens-ip`). Slå på i pumpen: meny `7.5.9` (NIBE M12676), port `502` | Lokalt, inget abonnemang, ingen extra hårdvara. Styrning via S-betan (bara kurvjustering S1) |
| F eller S där du inte kan eller vill koppla lokalt | **myUplink** | [myUplink](https://www.home-assistant.io/integrations/myuplink/) (Home Assistants egen) | Ingen hårdvara, men molnberoende och fördröjning på 1–2 minuter. Styrning bara med myUplink-betan |
| Äldre F-pumpar utan RS-485/nätverk (t.ex. F1226) | Stöds inte ännu | [ha-nibe-service-usb](https://github.com/tumik/ha-nibe-service-usb) finns som eget projekt (USB-serviceporten) | Andra entitetsnamn och ingen register-ID. NibePilot har inte kartlagt den |

Andra integrationer, som den egna myUplink-integrationen [jaroschek/home-assistant-myuplink](https://github.com/jaroschek/home-assistant-myuplink), namnger entiteterna på sitt eget sätt. NibePilot är byggd för Home Assistants inbyggda myUplink-integration. Med en annan integration kan auto-upptäckten missa entiteter, och då väljer du dem själv i listan. [nibe-heatpump-card](https://github.com/supersonical/nibe-heatpump-card) är bara ett visningskort och använder samma S-register som NibePilot (`30002`, `30006`, `30008`, `30009`, `30010`, `31029`, `31047`, `40027`).

## Vilka pumpar är kartlagda, och på vilken dokumentation?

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

*Bekräftad* betyder att någon har kört pumpen med NibePilot och sett rätt värden. *Bara dokumentation* betyder att registren kommer från källa A och B men att ingen har testat. Kör du en sådan pump: låt NibePilot gå i Simulering, jämför värdena med pumpens display och [rapportera](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml) vad du ser, så flyttas modellen till *bekräftad*. Alla register per modell: [modellmatris.md](modellmatris.md).

## NibeGW

NibeGW är en liten gateway på pumpens RS485. Den svarar pumpen och skickar registren vidare med UDP till Home Assistant. Den passar F-serien med RS485, till exempel F1145, F1245, F1155, F1255, F370, F470 och F750.

Pumpen måste ha tillbehöret **Modbus 40** aktiverat. Utan svar på RS485 larmar pumpen.

1. Bygg gatewayen med ESPHome: [elupus/esphome-nibe](https://github.com/elupus/esphome-nibe). Koppla den på samma RS485 som Modbus 40.
2. I Home Assistant: lägg till [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) och välj anslutning **NibeGW**.
3. Portarna är **lyssna 9999**, **läs 9999** och **skriv 10000**. `LOG.SET` och resten av portgenomgången står i [Nibe Heat Pump-dokumentationen](https://www.home-assistant.io/integrations/nibe_heatpump/).
4. Aktivera sensorerna och reglagen i tabellerna nedan. Många ligger dolda under **entiteter som inte visas**.
5. Vänta ungefär en halv minut tills värdena slutar vara `unavailable`.
6. I NibePilot väljer du **NibeGW / MODBUS40 (F-serie)** och kör **Sök & fyll i automatiskt**.

NibePilot skickar ingen rumstemperatur till pumpen (den virtuella RMU-40-speglingen är borttagen i 1.9.53). Inomhusregleringen styr via kurvjusteringen och läser din vanliga rumsgivare. Vill du ändå att pumpen själv ska visa en rumsgivare från Home Assistant, använd esphome-nibes egen virtuella RMU (`climate: platform: nibegw`) — se [exempel och varning mot dubbel innekompensering i anslutningsguiden](anslutning.md#virtuell-rmu-40-i-esphome-valfritt). Om NibePilots inomhusreglering är aktiv måste pumpens rumsgivarfaktor (`47402`) stå på **0** eller rumsgivarstyrningen (`47394`) stå på **Från**.

### Diagnostik (läsning)

Gå till **Inställningar → Enheter och tjänster → Nibe Heat Pump → din pump**. Under **Diagnostik**, visa de avstängda entiteterna och slå på de här.

| Namn i Home Assistant | `entity_id` | I NibePilot |
| :--- | :--- | :--- |
| `BT1 Outdoor Temperature` | `sensor.bt1_outdoor_temperature_40004` | Utetemperatur. Ta `BT1` (`40004`), inte medelvärdet `BT1 Average` (`40067`) |
| `BT2 Supply temp S1` | `sensor.bt2_supply_temp_s1_40008` | Framledning S1 |
| `EB100-EP14-BT3 Return temp` | `sensor.eb100_ep14_bt3_return_temp_40012` | Returledning |
| `Calc. Supply S1` | `sensor.calc_supply_s1_43009` | Beräknad framledning S1. Ta värmens börvärde, inte kylans framledning |
| `EB100-EP14-BT10 Brine In Temp` | `sensor.eb100_ep14_bt10_brine_in_temp_40015` | Köldbärare in, borrhål 1 (bergvärme) |
| `EB100-EP14-BT11 Brine Out Temp` | `sensor.eb100_ep14_bt11_brine_out_temp_40016` | Köldbärare ut, borrhål 1 (bergvärme) |
| `BT7 HW Top` | `sensor.bt7_hw_top_40013` | Varmvatten topp |
| `BT6 HW Load` | `sensor.bt6_hw_load_40014` | Varmvatten laddning |
| `Degree Minutes (16 bit)` | `sensor.degree_minutes_16_bit_43005` | Gradminuter, avläsning |
| `Compressor State EP14` | `sensor.compressor_state_ep14_43427` | Kompressor på/av (on/off-pump) |
| `Supply Pump Speed EP14` | `sensor.supply_pump_speed_ep14_43437` | GP1 värmebärarpump (%) |
| `Chargepump speed` (F730/F750) | `sensor.chargepump_speed_43181` | GP1 laddpump (%) på F730/F750 i stället för 43437 |
| `EP14-GP2 Brine Pump Status EP14` | `sensor.ep14_gp2_brine_pump_status_ep14_43439` | GP2 köldbärarpump (bergvärme) |
| `Int. el.add. Power` | `sensor.int_el_add_power_43084` | Elpatron (kW) |
| `Prio` | `sensor.prio_43086` | Prioritet, värme eller varmvatten |
| `Alarm` | `sensor.alarm_45001` | Larm. Ett aktivt larm pausar skrivningarna. Svarar givaren `unknown` eller `unavailable` pausas de också |

Beroende på pump:

- **Inverter:** `Compressor Frequency, Actual` (`43136`).
- **Frånluft / FLM:** `BT20 Exhaust air temp. 1` (`40025`) och `BT21 Vented air temp. 1` (`40026`).
- **Luft/vatten:** `EB100-BT16 Evaporator temp` (`40020`).
- **Fler klimatsystem:** framledning och kurvjustering för S2–S4.
- **Två borrhål:** hål 2 är oftast en egen givare i Home Assistant. Peka ut den under System när **Antal borrhål** står på 2.

### Konfiguration (reglage)

Under **Konfiguration**, slå på de här. Kolumnen *Skriver* visar vilka NibePilot ändrar i Skarp drift. Resten läses bara och visas.

| Namn i Home Assistant | `entity_id` | I NibePilot | |
| :--- | :--- | :--- | :--- |
| `Heat Offset S1` | `number.heat_offset_s1_47011` | Kurvjustering S1, huvudstyrningen. Oftast redan på | **Skriver** |
| `Hot water comfort mode` | `select.hot_water_comfort_mode_47041` | Varmvattenläge: Ekonomi, Normal, Lyx | **Skriver** |
| `Temporary Lux` | `select.temporary_lux_48132` | Knappen **Starta extra varmvatten** | **Skriver** |
| `Period HW` | `number.period_hw_47134` | Minimera (period 0 + Ekonomi) vid högt elpris (inget garanterat stopp) | **Skriver** |
| `Allow Heating` | `switch.allow_heating_47371` | Tillåt värme. Valfri. NibePilot stänger aldrig av den, och slår bara på den igen om ett äldre Sommarläge lämnat den avslagen | Läser |
| `Operational mode` | `select.nibe_operational_mode_47137` | Pumpens driftläge (Auto/Manuellt/Endast tillsats). Auto rekommenderas | Läser (skriver aldrig) |
| `Heat Curve S1` | `number.heat_curve_s1_47007` | Värmekurva S1. Oftast redan på. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Degree Minutes (16 bit)` | `number.degree_minutes_16_bit_43005` | Gradminuter. Ändras aldrig | Läser |
| `Stop Temperature Heating` | `number.stop_temperature_heating_47375` | Stopp av värme. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Stop Temperature Additive` | `number.stop_temperature_additive_47376` | Stopp av tillsats. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Min Supply System 1` | `number.min_supply_system_1_47015` | Min framledning S1. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Max Supply System 1` | `number.max_supply_system_1_47019` | Max framledning S1. Ändras bara när du själv bekräftar | Läser (manuellt) |
| `Stop temperature HW Economy/Normal/Luxury` | `number.stop_temperature_hw_*_4704x` | Varmvattnets stopptemperaturer (valfria) | Läser |
| `DM start heating` | `number.dm_start_heating_47206` | Start-gradminuter (valfri, rådgivaren) | Läser |

När entiteterna är på: **NibePilot → System & Entiteter → Sök & fyll i Nibe-entiteter automatiskt → Spara ändringar**.

## S-pumpar och andra med Modbus TCP

S-serien (`S1155`, `S1156`, `S1255`, `S1256`, `S735`, `S2125` samt `SMO S40`) och en del nyare moduler har **Modbus TCP** i pumpen (meny `7.5.9`, port `502`). Den vägen ger fler och snabbare värden än myUplink och är **det rekommenderade sättet om NibePilot ska styra en S-pump**: lokalt, utan abonnemang och utan extra hårdvara. Styrning är en beta (S-betan, bara kurvjustering S1 `40031`). Utförlig steg-för-steg-guide: [anslutning.md](anslutning.md#modbus-tcp-s-serie).

1. Koppla pumpen till nätverket (meny `5.2`) och slå på Modbus TCP (meny `7.5.9`, NIBE-dokument M12676). Skrivning måste vara tillåten.
2. I Home Assistant: lägg till [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) och välj Modbus, adressen `tcp://pumpens-ip:502`.
3. Aktivera sensorer och reglage under **Diagnostik** och **Konfiguration**. **Obs:** S-serien använder andra Modbus-register än F-serien (inte `40004`!), till exempel `30002` BT1, `30006` BT2, `30008` BT3, `30009`/`30010` BT7/BT6, `30011`/`30012` BT10/BT11, `31029` prio, `31976` larm, `40012` gradminuter, `40027` kurva S1, `40031` offset S1, `40057` VV-behov, `40698` mer varmvatten (källa: yozik04/nibe, samma filer som Home Assistant använder). Utan S-betan skriver NibePilot inget till S-serien.
4. Välj din S-modell i NibePilots modellväljare först – då anpassas registertips och auto-upptäckt automatiskt till S-seriens register. Välj **Modbus TCP (S-serie)** och kör **Sök & fyll i automatiskt**.

Kör du S-serien via **myUplink** prioriterar NibePilot `binary_sensor.*_alarm` före `sensor.*_alarm_number`, godkänner S1256 `sensor.degree_minutes_40012` (`DM`) och väljer `calculated_supply_climate_system_1` framför `maximum_allowable_calculated_supply`, medan `40159`-switchar och `Hz`-sensorer blockeras från `dm_start_heating` (dold som standard på inverter).

Samma Modbus-steg gäller varje pump som redan har Modbus TCP, inte bara S-serien. myUplink kan ligga kvar för annat, men styrningen och de extra registren kommer från Modbus-entiteterna.

## Två borrhål

I startguiden, och under **System**, väljer du **Antal borrhål**: 1 eller 2. Med två hål visas båda temperaturerna på flödesschemat, in och ut.

Hål 1 är pumpens BT10 och BT11. Hål 2 är ofta en egen givare i Home Assistant, inte ett standardregister. Peka ut den under **System & Entiteter** när valet står på 2. Ligger båda hålen på samma slinga räcker ett givarepar, och då lämnar du valet på 1.

## 2. Slå på entiteterna i Home Assistant

Nibe-integrationerna skapar många entiteter avstängda. NibePilot kan bara se dem som är på.

1. **Inställningar → Enheter och tjänster → Nibe Heat Pump** (eller **myUplink**) → din pump.
2. Under **Diagnostik** och **Konfiguration**, öppna **entiteter som inte visas**.
3. Aktivera givarna och reglagen. På NibeGW och Modbus är det tabellerna i avsnittet **NibeGW**. På myUplink heter de som i appen, till exempel `Current outd temp (BT1)` och `comfort mode`.
4. Vänta ungefär en halv minut tills värdena slutar vara `unavailable`.

Minst det här, annars blir översikten och styrningen tom:

- Ute (BT1), framledning (BT2) och retur (BT3)
- Varmvatten topp (BT7) och laddning (BT6)
- Gradminuter
- Kurvjustering S1 och värmekurva S1
- Varmvattenläge
- Kompressor: status om pumpen är on/off, frekvens i Hz om den är inverter
- Larm

Bergvärme behöver också köldbärare in och ut (BT10, BT11) och köldbärarpumpen GP2. Frånluft behöver frånluft och avluft (BT20, BT21). Luft/vatten behöver förångaren (BT16). Har du fler klimatsystem aktiverar du framledning och kurvjustering för S2–S4 också.

Om **Nibe rumsgivarstyrning** (`47394`) står på sköter pumpen den zonen själv. På F-serien och äldre gäller det när **Nibe rumsgivarfaktor** (`47402`) är över 0. På S-serien finns ingen faktor, så på eller av räcker. NibePilot skriver då inte kurvjusteringen dit, för pumpen tar tillbaka den. Sätt rumsgivaren på Från om kurvan ska få styra. På F-serien går det också att sätta faktorn på 0. Varmvatten och gradminuter påverkas inte. *Obs:* Fälten för `47394`/`47402` ligger under **3. Pumpar, Kompressor & Drift** (valfri spärrkontroll) — lämna dem tomma om du inte använder Nibes egen rumsgivare och lägg aldrig din vanliga `°C`-termometer där (NibePilot ignorerar `°C`-givare i de fälten och varnar under *Diagnostik*).

På NibeGW och Modbus är den fullständiga listan tabellerna ovan. På myUplink finns färre fält. Tomma rutor för kurva, stopp av värme, stopp av tillsats och varmvattenperiod är då väntat, och de hoppas över.

## 3. Startguiden i NibePilot

Öppna NibePilot i sidomenyn. Första gången kommer startguiden.

1. Välj din **Nibe-modell** i den grupperade modellväljaren (22 konkreta modeller i F- och S-serien samt Anpassad) samt anslutningen från steg 1. Pumptyp, kompressortyp och rätt registerkarta (F-serie vs S-serie) fylls i automatiskt. Entitetsväljaren anpassar sina förslag efter vald modell, anslutningsprofil och antal klimatsystem (`S1`–`S4`).
2. Kontrollera eller finjustera radiatorsystem eller golvvärme, antal klimatsystem, antal borrhål och elområde.
3. Klicka **Sök & fyll i automatiskt**.
4. Kontrollera att rutorna fått ett `sensor.`- eller `number.`-id, och klicka **Slutför**.

Samma sak görs senare under **System & Entiteter** med **Sök & fyll i Nibe-entiteter automatiskt** och **Spara ändringar**. När du klickar på automatisk sökning hämtar NibePilot en färsk entitetslista från Home Assistant och uppdaterar pumpentiteterna (t.ex. om du bytt från myUplink till Modbus), medan husets egna givare lämnas orörda. Hittas inga aktiva Nibe-entiteter visas en påminnelse om att slå på dem i Home Assistant först. Om du väljer **Anpassad modell** tillsammans med lokal **NibeGW** eller **Modbus TCP** behöver du ange `F-serie` eller `S-serie` för att skrivningar ska tillåtas; har du fler än ett klimatsystem (`climate_systems > 1`) kräver skrivfälten `S1`–`S4` antingen systemmarkör i namnet eller verifierat kretsregister.

Ovanför entitetslistan i **System & Entiteter** visas en blänkare med entiteter som kan sättas på: **tillgängliga att mappa** (klicka på raden för att hoppa till rätt fält), **entiteter som finns i HA men är otillgängliga** (`unavailable`/`unknown` — kontrollera eller aktivera dem i Home Assistant först) och **valfria platser utan kandidat** (visas dämpat — valfritt, inget fel). Redan mappade fält och funktioner som är avstängda utan kandidat visas inte. Entiteter som är inaktiverade i Home Assistants register syns inte i blänkaren, eftersom den bara läser state-cachen (utanför blänkaren använder NibePilot sedan `1.9.22` Home Assistants WebSocket API skrivskyddat för att räkna avstängda entiteter när autosökningen inte hittar några pumpentiteter samt vid myUplink-kontrollen).

Varje rad har en prick:

- **Grön prick och ett värde** betyder att entiteten finns och svarar.
- **Ej vald** betyder att rutan är tom. Kör sökningen igen, eller klistra in `entity_id` från Home Assistant.
- **Saknas i HA** eller `unavailable` betyder att id:t är fel, eller att entiteten fortfarande är avstängd i integrationen.

## 4. Husets egna enheter

De här finns inte i pumpen. Auto-upptäckt hittar dem bara om namnet liknar Nord Pool, Tibber, Shelly 3EM, väder eller CO₂. Övriga (t.ex. en Aqara-termometer för inomhus) väljer du enkelt via den sökbara entitetsväljaren (*Rekommenderade* / *Alla*) eller klistrar in `entity_id` under **System & Entiteter → Husets givare** och sparar.

| I NibePilot | Vad du pekar på | Behövs för |
| :--- | :--- | :--- |
| Inomhusgivare S1 | En `sensor` med rumstemperatur, till exempel en termometer i vardagsrummet | Inomhusreglering |
| Elprissensor | Nord Pool, Tibber eller Energi Data Service, enhet `kr/kWh` | Elpris och VV-AI |
| Väderentitet | En `weather`-entitet, om du inte vill använda SMHI via koordinater | Väderprognos |
| Effektmätare hus | Tibber Pulse, HomeWizard P1 eller annan huvudsäkring/P1-mätare, i W eller kW. Minus betyder att el går ut på nätet | Effektvakt och solöverskott |
| Elmätare värmepump | Shelly 3EM / Shelly Pro 3EM (F-serie) eller S-seriens inbyggda EM (`pump_power_sensor`), i W eller kW. För luft/vatten finns även **Elmätare värmepump 2 – Utedel** (`pump_power_sensor_2`) som summeras automatiskt (pausar pump-kW-värdet om en av två mätare tappar kontakt). Har du dessutom en separat **annan värmepump** (t.ex. luftvärmepump) kan du välja `other_heat_power_sensor` (effektsensor W/kW; ren kWh-mätare stöds inte i 1.9.58) — den visas separat i rapporten och räknas aldrig in i NIBE-pumpens el | Mätt pumpenergi/kostnad dygnsvis i historik & Rådgivare (rådgivarens månadskostnad är uppskattad utifrån mätartäckning: 24h mätning vid ≥ 18 h, skalad vid 6–18 h), prisjämförelse mot periodsnitt, smartare effektvakt och anti-ping-pong vid solöverskott |
| CO₂ och fukt | Givare i frånluftshus eller hus med FLM | Fläkt |
| Bortaläge | En `input_boolean` eller switch som är på när ni är bortresta (kan kombineras med **Planerad hemkomst** för automatisk förvärmning & auto-avstängning) | Bortaläge |

Elpris kan också hämtas utan sensor, antingen med en Tibber-token under Elpris (token lagras separat i `tibber_token.json`, inte i `config.json`) eller via elprisetjustnu.se för SE1–SE4. Koordinater för väder ställs under System om du väljer SMHI/Open-Meteo.

I **Skarp drift** används bara riktiga priser och prognoser, eller den cache som fortfarande gäller. Ett avbrott mot Tibber, elprisetjustnu.se eller vädertjänsten ger påslag `0`. En påhittad kurva används bara i simulering. En Home Assistant-väderentitet utan det gamla prognosattributet läses via vädertjänsten `get_forecasts`.

## 5. Se att det lever, sedan Skarp drift

Stå kvar i **Simulering**. Översikten ska visa ute, framledning, varmvatten och elpris. Beslutsloggen skriver vad NibePilot *skulle* göra. Inget skickas till pumpen.

Under **Översikt** finns kortet **Energi och kostnad** för elpatron, hus och pump: mätt kWh, kostnad i kronor och jämförelse med föregående period. Har du både husmätare och pumpmätare räknas de från samma dag, så att de går att jämföra. **Nollställ från idag** gör att summorna börjar om i dag, och **Visa all historik** tar tillbaka allt. Ingen data raderas, och CSV-exporten under *Diagnostik och logg* innehåller alltid alla dygn (där kan du även ladda ner hela beslutsloggen för de senaste 7 dygnen som CSV). När en inställning skiljer sig från sitt standardvärde visas `Standard: ...` och en liten **Återställ**-knapp under fältet; knappen ändrar bara fältet i formuläret tills du trycker **Spara**. Vill du styra måltemperaturen för S1 från en egen Home Assistant-entitet (`input_number`, `number` eller `sensor`, 15–25 °C) mappar du *Måltemperatur S1 från HA* under *System & Entiteter*; vid saknat eller orimligt värde används NibePilots eget mål. Under *Värmekurva & Läge* kan du även slå på valfritt meddelande (`notify.*` eller `script.*`) som bara skickas efter att en ändring bekräftats av pumpen. När elprisets timplan är aktiv följer även varmvattnet samma prisplan som värmen; vill du stänga av förvärmning i prisdalar men behålla sänkning vid pristoppar sätter du *Max förvärmning i prisdal* till `0`. Fönster som bara skulle upprepa samma siffror visas inte förrän det finns mer historik. Saknas mätning för en del döljs den, aldrig som 0. Konfigurationsvarningar vid laddning (t.ex. rensade mappningar, okända nycklar) visas som lista under **Diagnostik & Logg**.

**Förvärmning inför hemkomst:** När förvärmningen väl har startat ligger den kvar tills hemkomsten, även om huset hinner bli varmare (eller tills du stänger av bortaläget eller ändrar hemkomsttiden). De sista 3 timmarna står varmvattnet på minst *Normal* så att tanken laddas, oavsett elpris. Hur tidigt förvärmningen startar räknas först med en tumregel (frånluftspumpar får längre tid). Efter varje förvärmning i *Skarp drift* sparas hur snabbt huset faktiskt värmdes (°C per timme, per utetemperaturband), och nästa uppskattning bygger på de senaste mätningarna.

När du slår på **Skarp drift** kan du kryssa i **Rensa beslutsloggen**. Då töms loggen och den nya körningen börjar på en tom lista. Kryssar du inte i rutan ligger den gamla loggen kvar.

**Prickarna i menyn:** grön prick vid en modul (Inomhusreglering, Väderprognos, Elpris, Varmvatten, Ventilation) betyder att modulen är påslagen. Vid *Värmekurva & Läge* är pricken grön när NibePilot styr kurvjusteringen i Skarp drift, eller när elpatronvakten eller bortaläget är på. Grå prick betyder avstängd.

När det ser rätt ut: slå på en modul i taget, till exempel inomhus eller elpris, och läs loggen ett tag. **Skarp drift** frågar om bekräftelse. Skarp drift styr fullt ut på F-serien via NibeGW. På S-serien (Modbus TCP) och via myUplink styr den bara kurvjustering S1, och bara om du själv slagit på respektive beta. Första gången sparas pumpens kurva, offset, varmvattenläge och värmespärr. Paus, simulering och **Återställ pumpens ursprung** lägger tillbaka den. Vid omstart eller uppdatering av tillägget skrivs i stället din inställda grundförskjutning tillbaka. Misslyckas ett värde fortsätter de andra, och loggen visar vilka som inte kom tillbaka.

Varmvattenläget **Minimera (period 0)** skriver period `0` och sätter varmvattenläget på **Ekonomi** (inklusive direkt när VV-AI har laddat klart upp till planens måltemp). Pumpen lägger då så lite tid som möjligt på varmvatten, men den laddar ändå om tanken går under starttemperaturen för Ekonomi — bekräftat på **F1245** och **F750** — så det är inget garanterat stopp. Vill du undvika laddning under dyra timmar: sänk starttemperaturen för Ekonomi i pumpen. NibePilot loggar en rad när pumpen laddar varmvatten trots aktivt Minimera-läge. Saknas periodregistret, till exempel via myUplink, skrivs bara **Ekonomi**, så pumpen inte ligger kvar i Lyx under den dyraste timmen. I **VV-AI** väljer du själv mellan **1 vecka (168 h)** och **2 veckor – udda & jämn vecka (336 h)** vid olika vanor varannan vecka (t.ex. skiftarbete, hemmajobb eller barn varannan vecka). VV-AI tar aldrig över styrningen förrän hela cykeln (`168 h` respektive `336 h`) har observerats — tills datan finns styr **Elprisnivåer** (högst **Normal** så tanken inte körs upp i onödig Lyx, eller Normalläge om elpris är av) medan VV-AI samlar in förbrukningsdata på BT6 i bakgrunden och slår över automatiskt när cykeln är komplett. Extra varmvatten och direktreglage använder samma skrivskydd som den vanliga cykeln: bara Skarp drift, ingen annan styrning aktiv, och inget larm. Om en trådbunden pumpgivare (t.ex. utegivare BT1 eller Nibes BT50) håller exakt samma temperatur över natten medan pumpens övriga telemetri uppdateras fortsätter styrningen normalt, medan blockerade skrivningar alltid redovisar pumpens verkliga kurvjustering.

**Larm och kvittering:** Ett aktivt larm – eller en kopplad larmgivare som svarar `unknown` eller `unavailable` – stoppar alltid skrivningar till pumpen. Om en numerisk larmgivare ger en känd eller kvarhängande felkod kan just den aktiva koden kvitteras direkt i larmbannern för pågående händelse (och återaktiveras under *Diagnostik*). Kvitteringen nollställs automatiskt när givaren återgår till OK, och nya eller andra larmkoder stoppar alltid driften. Binära larmgivare (`binary_sensor`) kan inte kvitteras.

**Värmestoppsvakt (från 1.9.54):** Under *Värmekurva & Läge → Säkerhet* finns *Varna när pumpen inte värmer* (`safety.heat_stop_alert_enabled`, på som standard). Den skickar en Home Assistant-notis (`nibepilot_heat_stop`, samt till `write_notify_target` om den är på) om uppmätta gradminuter legat på eller under `−200` i 2 timmar utan att stiga, framledningen legat minst 4 °C under beräknad utan att stiga, kompressorn stått still (rå frekvens `≤ 5 Hz`) och elpatronen inte gått. Den fungerar i alla tre driftlägen (Skarp drift, Simulering och Pausad), gör bara läsning och notis och ändrar aldrig något i pumpen. Notisen tas bort automatiskt när gradminuterna stigit minst 20 GM eller kompressorn gått i 10 minuter. Gränserna bygger på ett enskilt fall och är ett första förslag.

**Larm, meddelanden och avfrostning (från 1.9.22):** Nibe skiljer på *larm* (röd lampa, loggas, stoppar drift) och *informationsmeddelanden* (grön eller vit lampa, loggas inte, går över av sig själva). NibePilot gör likadant:

- **S-serien:** koppla gärna `Class 1 alarm` (`32196`) och `Defrosting (EB100-EP14)` (`31820`), både via Modbus TCP och myUplink. *Sök & fyll i automatiskt* hittar dem. Klass 1-flaggan bestämmer: står den på 0 är ett nummer i `Alarm number` (`31976`) bara ett meddelande, står den på 1 är det ett riktigt larm.
- **Kod 221 under avfrostning** är inget larm. Nibes larmlista kallar 221 "Lågtryckslarm", men på S-serien visas koden vid varje avfrostning och syns inte i pumpens larmlogg. Är avfrostning kopplad och aktiv visas "Avfrostning pågår". Är den inte kopplad väntar NibePilot 20 minuter innan 221 räknas som larm.
- **Kod 183** (avfrostning pågår), **270** (kompressorn förvärms) och **561** (EEV-kalibrering på S1156/S1256) är alltid meddelanden.
- Alla andra koder är larm och stoppar skrivningar som tidigare.

Meddelanden visas som en lugn blå rad högst upp, aldrig som rött larm.

Kör du NibePi samtidigt, pausa den styrningen först. Då skriver inte två system till samma register.

**Vem styr pumpen?** Startguiden frågar det först: *NibePilot styr* (F-serien via NibeGW), *Jag styr i myUplink* (NibePilot övervakar) eller *S-serie lokalt* (övervakning, styrning av kurvjusteringen som beta). Etiketten högst upp visar alltid läget: *NibePilot styr pumpen*, *Simulering: inget skrivs*, *Pausad* eller *Endast övervakning*. När anslutningen inte kan styra varmvattnet (S-seriens Modbus TCP-beta eller myUplink) visas *Styrs av pumpen* i beslutsloggen, översikten och varmvattenfliken. Ändras kurvjusteringen på pumpen, i myUplink eller av en automation medan NibePilot styr, loggas det, en avisering visas i Home Assistant och NibePilot pausar sin styrning där i 45 minuter (`safety.foreign_change_pause_hours = 0.75`, 0 = ingen paus) — eller tills pumpen är tillbaka på NibePilots värde, då styrningen fortsätter direkt och aviseringen tas bort. Spara inställningarna för att återuppta direkt.

**S-serien, beta:** Under *System och entiteter* finns reglaget *Låt NibePilot styra kurvjusteringen (beta)* när anslutningen är Modbus TCP. Bara kurvjustering S1 på register 40031 skrivs. Nödtaket är 48 skrivningar och 40 K per dygn (som för F-serien), och hålltid och pendlingsvakt gäller som för alla pumpar, och betan stängs av direkt om pumpen inte tar ett värde. Stäng av Smart prisanpassning och värmescheman i pumpen och i myUplink först.

**Ändra pumpens inställningar:** Under *Värmekurva & Läge* visas värmekurva S1–S4, stopp värme, stopp tillsats och min/max framledning S1 med märket *I pumpen*. På F-serien via NibeGW i Skarp drift kan du ändra dem med − och +. NibePilot frågar först ("Ändra Max framledning S1 från 55 till 54 °C?"), skriver bara efter ja, loggar ändringen och kontrollerar pumpens värde efter en minut. En ändring är högst 3 steg på kurvan eller 10 °C, och pumpens egna min/max gäller. Med myUplink, Modbus TCP eller i Simulering visas värdena bara, med en rad om var de ändras. Automatiken rör aldrig dessa inställningar. Är knapparna gråa med texten *Ingen entitet kopplad än*: slå på entiteten i Home Assistant (till exempel `Min Supply System 1` och `Max Supply System 1` under Nibe Heat Pump → Konfiguration), tryck *Sök & fyll i automatiskt* under *System & entiteter* och sedan *Spara*. Knapparna på brickorna sparas direkt. Övriga inställningar på sidan sparas med *Spara ändringar*.

**Kontroll efter skrivning, tak och vakthund:** Varje skrivning jämförs med pumpens verkliga värde vid nästa avläsningar (med ~10 min väntetid för read-back innan ev. extern-ändringspaus löser ut, eftersom NibeGW kan rapportera ett skrivet värde 6–7 min sent). Tar pumpen inte värdet inom 10 minuter syns det under *Diagnostik och logg* i rutan *Skrivningar till pumpen som behöver koll* och skrivningar dit pausas i 30 minuter. Dyker exakt det skrivna värdet upp senare räknas det som en sen bekräftelse: varningen och pausen tas bort och det räknas inte som en ändring utanför NibePilot. Kurvregleringen använder det grövre av valt steg och pumpentitetens eget steg, avrundar halva steg uppåt bort från noll, håller ett dödband på `0,55 × steg` mot gällande mål (även vid återgång till grunden) och godtar ett nytt mål först efter hålltiden: 45 min (Aktiv), 60 min (Normal) eller 75 min (Försiktig) under *Elpris → Styrningens tempo* (syns även när prisstyrningen är av), där Auto väljer Aktiv för bergvärme och Försiktig för frånluft, luft/vatten och okända modeller. Bara säkerhetsvakter (elpatron, effektvakt, innegolv, kallt hus), ändrad grundförskjutning samt **bortaläge på/av** (`1.9.60`, `#97`) går förbi hålltiden. Elpriset läggs i en timplan: en timme räknas som dal eller topp om den ligger i den billigaste eller dyraste kvartilen av kända priser 24 h före och 24 h efter timmen, och minst 10/15/20 % från deras median (inte kalenderdygnet, så midnatt ger inga falska dalar eller toppar), block kortare än 2 h (Försiktig 3 h) räknas inte, och prisspikar över 4 kr/kWh får bara sänka. *Innetemp-tak vid billigt elpris* (på som standard, 0,5 °C) spärrar prishöjningar när rummet redan är så mycket varmare än målet (släpper 0,3 °C under gränsen), som en spegling av *Innetemp-golv vid dyrt elpris* för sänkningar; båda kräver inomhusstyrning och följer från `1.9.60` (`#103`) samma effektiva mål S1 som inne-termen (inklusive bortalägets sänkning och eventuellt mål från Home Assistant). Home Assistant-sensorn `sensor.<prefix>_hotwater_mode` rapporterar `minimise` (inte `blocked`) när Minimera är aktivt. Pendlingsvakten ställer kurvjusteringen på grundförskjutningen i 6 h om den vänder fler än 5/4/3 gånger på 6 h utan att något planerat skäl ändrats, och skickar en notis. Innegivaren snittas 30/45/60 min. Vid kort bortfall av innegivaren (t.ex. under en omstart av Home Assistant) hålls senaste utjämnade innevärdet i upp till **10 minuter** (`1.9.65`, `#115`); saknas givaren längre släpps innetermen. En innegivare eller utegivare som inte rapporterat på `stale_sensor_max_min` (standard 150 min) används inte, och det står i loggen; ett oförändrat värde räknas inte som inaktuellt så länge Home Assistant fortfarande får rapporter från givaren (`last_reported`). Ligger kompressorstarterna senaste dygnet klart över pumpens eget 7–14-dagarssnitt halveras prisutslaget i 8 h. Nödtaket är 48 skrivningar per entitet och 40 K kurvändring per dygn för F och S-betan (sparas över omstart, nollställs kl. 00:00, kan ändras under säkerhetsinställningarna). **myUplink-betan** har ett rullande tak på **8 skrivningar och 8 K per 6 h** (där kurvan står kvar utan återgång till grunden tills fönstret släpper) samt ett dygnstak på **24 skrivningar och 20 K**. När dygnstaket nås ställer NibePilot en gång tillbaka kurvjusteringen till grundförskjutningen (även förbi taket), skickar en notis i Home Assistant och ändrar sedan inget mer förrän kl. 00:00. Skickas samma målvärde igen medan förra skrivningen fortfarande väntar på bekräftelse räknas det inte som ny kurvändring, och NibePilot håller inne med en sådan omskrivning i upp till 3 minuter så att NibeGW hinner läsa tillbaka värdet. Är larmstatus okänd skrivs ingenting; de första 3 minuterna efter start (eller efter att Home Assistant svarar igen) visas det bara som att NibePilot väntar på larmstatus, och först därefter loggas spärren. Med inomhusstyrning påslagen sänker NibePilot aldrig kurvan när det är mer än 1,5 °C kallare inne än målet (vakthunden). **Smart Elpatronvakt** (av som standard) läser på F-serien via NibeGW pumpens egna gradminutgränser (`47206 − 48072`, inställning *Läs tillsatsstart från pumpen*, på som standard; faller annars tillbaka på manuellt värde), vilar automatiskt när både aktuell utetemperatur och 24-timmarsmedelvärde ligger minst 1 °C över pumpens lästa *Stopp tillsats* (`47376`) medan elpatronen står still, och har 50 GM hysteres med en mellanzon där inga nya pris- eller väderhöjningar startas. Från `1.9.59` gäller utegränsen *Släpp fram innehöjning vid utetemp under (°C)* (`allow_heater_below_outdoor_c`, standard `−20 °C`, 1 °C hysteres) även med innegivare — bara för innehöjning (regel C); höjningar för elpris och väder förblir spärrade nära elpatronstart. Under *Inomhusreglering* kan du även slå på **Vädrings- & chockfallsskydd** (`av` som standard) så att ett plötsligt kallras vid rumsgivaren (t.ex. öppet fönster) hålls tillbaka upp till vald hålltid innan vanlig reglering tar vid.

**Kurvbedömning i Rådgivning (från 1.9.25):** NibePilot föreslår ingen kurva ur en tabell, eftersom rätt kurva beror på huset. I stället tittar rådgivaren på de senaste 7 dygnens timmar med värmedrift (inte varmvatten, inte över värmestopp). För varje timme räknas hur mycket extra NibePilot fick lägga till grundförskjutningen, plus hur långt innetemperaturen låg från målet. Det kräver en innegivare och minst 5 dygn och 60 timmar med data.
- Behovet är litet (under 1 K i snitt): *Värmekurva X passar huset*.
- Behovet är ungefär lika stort oavsett väder: grundförskjutningen bör höjas eller sänkas ett steg.
- Behovet växer när det blir kallare (minst 1,5 K skillnad mellan kallaste och mildaste tredjedelen, och minst 5 °C skillnad i utetemperatur): kurvan bör höjas eller sänkas ett steg.
Det följer NIBE:s egen regel i manualen: är det för kallt eller varmt oavsett väder, ändra förskjutningen ett steg; ändras innetemperaturen med utetemperaturen, ändra kurvans lutning ett steg (meny 1.9.1 på F-serien, 1.30.1 på S-serien), och vänta ett dygn mellan ändringarna. NibePilot ändrar aldrig kurvan själv.

**Värmebärarens ΔT och köldbäraren:** GP1 i Auto ställer själv in sin fart efter temperaturdifferensen i meny 5.1.14 (F-serien), så NibePilot ger inga råd om GP1. Rådgivaren varnar bara om ΔT är högt (över 9 K för radiatorer), som kan tyda på smutsfilter eller stängda ventiler. För köldbäraren anger NIBE 2–5 K mellan in och ut (BT10/BT11).

**Graferna (från 1.9.25):** Alla tidsgrafer har en tidsaxel och delar upp olika enheter i egna rutor under varandra, i stället för två y-axlar i samma ruta. Samma färg betyder alltid samma sak: framledning orange, retur blå, börvärde grå streckad, kurvjustering lila, ute grön-blå. Senaste värdet står vid slutet av varje linje. En streckad linje märkt *Nu* visar var du är just nu i alla tidsgrafer (från 1.9.62). Peka eller tryck i grafen för alla värden vid den tiden. I *Drifthistorik* väljer du med knapparna vilka rutor som visas (gradminuter är av från början); grön och röd bakgrund markerar periodens billigaste och dyraste fjärdedel av timmarna, och en röd remsa visar när elpatronen gick.

**Borrhålskoll:** För bergvärme jämför rådgivningen köldbäraren in (BT10) de senaste 14 dygnen med samma period i fjol, när det finns ett års egen historik, och varnar också om köldbäraren gått ner till −5 °C.

**Hälsokoll med kompressorloggen (från 1.9.22, F-serien via NibeGW):** Slå på `Compressor starts EB100-EP14` (43416), `Tot. op.time compr. EB100-EP14` (43420), `Tot. HW op.time compr. EB100-EP14` (43424), `BT14 Hot Gas Temp` (40018), `BT17 Suction` (40022) och `BT12 Condensor Out` (40017) i Home Assistant och tryck *Sök & fyll i automatiskt*. Inget av dem skrivs. Efter några dygn visar *Rådgivning* starter per dag och minuter per start, med varning vid korta cykler (tumregel: under 20 minuter per start eller fler än 24 starter per dygn), och högsta hetgas senaste veckan jämfört med veckan innan. Pumpen har eget skydd och larm för hetgas, så NibePilot visar bara trenden.

**Rapport (veckovis från 1.9.22, månadsvis från 1.9.23, förbättrad i 1.9.58):** Varje måndag kl. 08 (eller den 1:a i månaden kl. 08) skickar NibePilot en sammanfattning som en avisering i Home Assistant med mätt energi först, temperaturer, kompressor, elpatron, kostnad/prisjämförelse, köldbärare, antal ändringar (bara om loggen täcker periodens start) och husets totala el sist. Det krävs minst **5 hela dygn** för vecka och **7 hela dygn** för månad (ett helt dygn har minst 20 timmars mätdata); annars skickas inget och kortet visar *För lite data* samt när nästa rapport skickas. Under *Diagnostik och logg* sparas beslutsloggen i 35 dygn (högst 5 000 rader) med två korta meningar och utfällbara detaljer. Den nya rapporten ersätter förra veckans/månadens, och inget skrivs till pumpen.

**Diagnostik till felrapporter:** *Ladda ner diagnostik* under *Diagnostik och logg* sparar inställningar, entiteter, skrivkontroller och de senaste 100 loggraderna i en fil. Token döljs och positionen avrundas. Bifoga filen i ditt ärende på GitHub.

**Skrivskydd och felsökning:** En ändring är högst 1 K åt gången. Ett värde utanför entitetens `min`/`max` avvisas och loggas, det skrivs aldrig till gränsen. Både `unavailable`- och `unknown`-entiteter hoppas över. Overifierade skrivmål (t.ex. okända `number.*`-val ur fliken *Alla*, förväxlade klimatsystem `S1`–`S4` eller okänd profil/pumpserie) blockeras alltid fail-closed på serversidan med `0` HA-skrivningar, och manuell backupåterställning respekterar single-writer-/larmspärrar utan att aktivera Skarp drift automatiskt. Ogiltiga config-uppdateringar och ogiltiga boolean/API-värden avvisas med `HTTP 400`, trasig eller ogiltig `config.json` säkerhetskopieras som `config.corrupt.<tidsstämpel>.json` med bevarade giltiga inställningar, och ohanterade `500`-svar döljer interna feltexter. Misslyckas en enskild skrivning fortsätter övriga kontroller, och den felande entiteten pausas med backoff (2–15 min) medan exakt entitet och HA-feltext visas i loggen/Diagnostik (nollställs direkt när du sparar ändringar). Om gradminuter bara läses från en skrivbar `number.*`-entitet markeras de som omätta (`~... GM`) i gränssnittet och används inte för automatiska GM-triggers eller historik (historik- och inomhusgrafer visar luckor vid saknad data i stället för `0`).

**Uppdatera tillägget:** Ser du inte en ny version direkt i Home Assistant, gå till **Inställningar → Tillägg → Tilläggsbutik → ⋮ → Sök efter uppdateringar** (*Check for updates*).
