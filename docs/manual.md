# Manual: koppla in pumpen och husets enheter

NibePilot läser och skriver **entiteter som redan finns i Home Assistant**. Den hämtar inte data från Nibe eller myUplink på egen hand. Ordningen är därför alltid densamma: först integrationen i Home Assistant, sedan startguiden i NibePilot.

Kort översikt av de tre sätten: [anslutning.md](anslutning.md). Samma NibeGW-lista visas under **Dokumentation** på tillägget i Home Assistant.

## 1. Välj hur pumpen redan är kopplad

| Du har | Välj i startguiden |
| :--- | :--- |
| NibeGW eller Modbus via [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) | **NibeGW / Modbus** |
| [myUplink](https://www.home-assistant.io/integrations/myuplink/) | **myUplink** |
| Osäker | **Auto** |

myUplink kräver Premium (*Ändra inställningar*) om NibePilot ska få skriva kurva och varmvatten. NibeGW och Modbus beskrivs här nedanför.

## NibeGW

NibeGW är en liten gateway på pumpens RS485. Den svarar pumpen och skickar registren vidare med UDP till Home Assistant. Den passar F-serien med RS485, till exempel F1145, F1245, F1155, F1255, F370, F470 och F750.

Pumpen måste ha tillbehöret **Modbus 40** aktiverat. Utan svar på RS485 larmar pumpen.

1. Bygg gatewayen med ESPHome: [elupus/esphome-nibe](https://github.com/elupus/esphome-nibe). Koppla den på samma RS485 som Modbus 40.
2. I Home Assistant: lägg till [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) och välj anslutning **NibeGW**.
3. Portarna är **lyssna 9999**, **läs 9999** och **skriv 10000**. `LOG.SET` och resten av portgenomgången står i [Nibe Heat Pump-dokumentationen](https://www.home-assistant.io/integrations/nibe_heatpump/).
4. Aktivera sensorerna och reglagen i tabellerna nedan. Många ligger dolda under **entiteter som inte visas**.
5. Vänta ungefär en halv minut tills värdena slutar vara `unavailable`.
6. I NibePilot väljer du **NibeGW / Modbus** och kör **Sök & fyll i automatiskt**.

RMU-40 över UDP hör till NibeGW. Den används när du vill ha en virtuell rumsgivare den vägen.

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
| `EP14-GP2 Brine Pump Status EP14` | `sensor.ep14_gp2_brine_pump_status_ep14_43439` | GP2 köldbärarpump (bergvärme) |
| `Int. el.add. Power` | `sensor.int_el_add_power_43084` | Elpatron (kW) |
| `Prio` | `sensor.prio_43086` | Prioritet, värme eller varmvatten |
| `Alarm` | `sensor.alarm_45001` | Larm. Vid larm pausas skrivningarna |

Beroende på pump:

- **Inverter:** `Compressor Frequency, Actual` (`43136`).
- **Frånluft / FLM:** `BT20 Exhaust air temp. 1` (`40025`) och `BT21 Vented air temp. 1` (`40026`).
- **Luft/vatten:** `EB100-BT16 Evaporator temp` (`40020`).
- **Fler klimatsystem:** framledning och kurvjustering för S2–S4.
- **Två borrhål:** hål 2 är oftast en egen givare i Home Assistant. Peka ut den under System när **Antal borrhål** står på 2.

### Konfiguration (skrivning)

Under **Konfiguration**, slå på reglagen NibePilot ska få skriva till.

| Namn i Home Assistant | `entity_id` | I NibePilot |
| :--- | :--- | :--- |
| `Heat Curve S1` | `number.heat_curve_s1_47007` | Värmekurva S1. Oftast redan på |
| `Heat Offset S1` | `number.heat_offset_s1_47011` | Kurvjustering S1, huvudstyrningen. Oftast redan på |
| `Degree Minutes (16 bit)` | `number.degree_minutes_16_bit_43005` | Gradminuter, skrivbar (snabbstart och elspetsvakt) |
| `Stop Temperature Heating` | `number.stop_temperature_heating_47375` | Stopp av värme |
| `Stop Temperature Additive` | `number.stop_temperature_additive_47376` | Stopp av tillsats |
| `Allow Heating` | `switch.allow_heating_47371` | Sommarläge, stänger av värmen |
| `Hot water comfort mode` | `select.hot_water_comfort_mode_47041` | Varmvattenläge: Ekonomi, Normal, Lyx |
| `Temporary Lux` | `select.temporary_lux_48132` | Knappen **Starta extra varmvatten** |
| `Period HW` | `number.period_hw_47134` | VV-blockering vid högt elpris |
| `Stop temperature HW Economy` | `number.stop_temperature_hw_economy_47049` | Stopptemp Ekonomi (valfri, VV-AI) |
| `Stop temperature HW Normal` | `number.stop_temperature_hw_normal_47048` | Stopptemp Normal (valfri, VV-AI) |
| `Stop temperature HW Luxury` | `number.stop_temperature_hw_luxury_47047` | Stopptemp Lyx (valfri, VV-AI) |
| `DM start heating` | `number.dm_start_heating_47206` | Start-gradminuter (valfri, läses av rådgivaren) |

När entiteterna är på: **NibePilot → System & Entiteter → Sök & fyll i Nibe-entiteter automatiskt → Spara ändringar**.

## S-pumpar och andra med Modbus TCP

S-serien (S1155, S1255, S2125 och liknande) och en del SMO/VVM har **Modbus TCP** i pumpen. Den vägen ger fler värden än myUplink: värmekurva, stopp av värme, stopp av tillsats, tillåt värme och köldbärare.

1. Slå på Modbus TCP i pumpen. Nibe beskriver det i dokument M12676.
2. I Home Assistant: lägg till [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) och välj Modbus, adressen `tcp://pumpens-ip`.
3. Aktivera samma sensorer och reglage som i NibeGW-tabellerna ovan. De heter med register, till exempel `sensor.bt1_outdoor_temperature_40004`.
4. I NibePilot väljer du **NibeGW / Modbus** och kör **Sök & fyll i automatiskt**.

Samma steg gäller varje pump som redan har Modbus TCP, inte bara S-serien. myUplink kan ligga kvar för annat, men styrningen och de extra registren kommer från Modbus-entiteterna.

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
- Gradminuter, både avläsning och det skrivbara värdet
- Kurvjustering S1 och värmekurva S1
- Varmvattenläge och Tillåt värme (sommarläge)
- Kompressor: status om pumpen är on/off, frekvens i Hz om den är inverter
- Larm

Bergvärme behöver också köldbärare in och ut (BT10, BT11) och köldbärarpumpen GP2. Frånluft behöver frånluft och avluft (BT20, BT21). Luft/vatten behöver förångaren (BT16). Har du fler klimatsystem aktiverar du framledning och kurvjustering för S2–S4 också.

Om **Rumsgivare styr** (47394) står på och **Rumsgivarfaktor** (47402) är över 0 sköter pumpen den zonen själv. NibePilot skriver då inte kurvjusteringen dit, för pumpen tar tillbaka den. Sätt rumsgivaren på Från, eller faktorn på 0, om kurvan ska få styra. Varmvatten och gradminuter påverkas inte.

På NibeGW och Modbus är den fullständiga listan tabellerna ovan. På myUplink finns färre skrivbara fält. Tomma rutor för kurva, stopp av värme, stopp av tillsats och varmvattenperiod är då väntat, och de hoppas över.

## 3. Startguiden i NibePilot

Öppna NibePilot i sidomenyn. Första gången kommer startguiden.

1. Välj **Bergvärme**, **Frånluft** eller **Luft/vatten**, och anslutningen från steg 1.
2. Fyll i modell, on/off eller inverter, radiatorer eller golvvärme, antal klimatsystem och elområde.
3. Klicka **Sök & fyll i automatiskt**.
4. Kontrollera att rutorna fått ett `sensor.`- eller `number.`-id, och klicka **Slutför**.

Samma sak görs senare under **System & Entiteter** med **Sök & fyll i Nibe-entiteter automatiskt** och **Spara ändringar**.

Varje rad har en prick:

- **Grön prick och ett värde** betyder att entiteten finns och svarar.
- **Ej vald** betyder att rutan är tom. Kör sökningen igen, eller klistra in `entity_id` från Home Assistant.
- **Saknas i HA** eller `unavailable` betyder att id:t är fel, eller att entiteten fortfarande är avstängd i integrationen.

## 4. Husets egna enheter

De här finns inte i pumpen. Auto-upptäckt hittar dem bara om namnet liknar Nord Pool, Tibber, väder eller CO₂. Annars klistrar du in `entity_id` själv under **System & Entiteter → Husets givare** och sparar.

| I NibePilot | Vad du pekar på | Behövs för |
| :--- | :--- | :--- |
| Inomhusgivare S1 | En `sensor` med rumstemperatur, till exempel en termometer i vardagsrummet | Inomhusreglering |
| Elprissensor | Nord Pool, Tibber eller Energi Data Service, enhet `kr/kWh` | Elpris och VV-AI |
| Väderentitet | En `weather`-entitet, om du inte vill använda SMHI via koordinater | Väderprognos |
| Effektmätare hus | Tibber Pulse, HomeWizard P1, Shelly 3EM, i W eller kW. Minus betyder att el går ut på nätet | Effektvakt och solöverskott |
| CO₂ och fukt | Givare i frånluftshus eller hus med FLM | Fläkt |
| Bortaläge | En `input_boolean` eller switch som är på när ni är bortresta | Bortaläge |

Elpris kan också hämtas utan sensor, antingen med en Tibber-token under Elpris eller via elprisetjustnu.se för SE1–SE4. Koordinater för väder ställs under System om du väljer SMHI/Open-Meteo.

## 5. Se att det lever, sedan Skarp drift

Stå kvar i **Simulering**. Översikten ska visa ute, framledning, varmvatten och elpris. Beslutsloggen skriver vad NibePilot *skulle* göra. Inget skickas till pumpen.

När du slår på **Skarp drift** kan du kryssa i **Rensa beslutsloggen**. Då töms loggen och den nya körningen börjar på en tom lista. Kryssar du inte i rutan ligger den gamla loggen kvar.

När det ser rätt ut: slå på en modul i taget, till exempel inomhus eller elpris, och läs loggen ett tag. **Skarp drift** frågar om bekräftelse. Första gången sparas pumpens kurva, offset, varmvattenläge och värmespärr. Paus, simulering och **Återställ pumpens ursprung** lägger tillbaka den.

Kör du NibePi samtidigt, pausa den styrningen först. Då skriver inte två system till samma register.

På myUplink kan det gå upp till 15 minuter mellan vanliga skrivningar. En grön prick som inte byter värde direkt efter Skarp drift är oftast det skyddet.
