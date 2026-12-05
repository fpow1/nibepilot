# Manual: koppla in pumpen och husets enheter

NibePilot läser och skriver **entiteter som redan finns i Home Assistant**. Den hämtar inte data från Nibe eller myUplink på egen hand. Ordningen är därför alltid densamma: först integrationen i Home Assistant, sedan startguiden i NibePilot.

Kort översikt av de tre sätten: [anslutning.md](anslutning.md). Registerlista för NibeGW: [DOCS.md](../nibepilot/DOCS.md).

## 1. Välj hur pumpen redan är kopplad

| Du har | Välj i startguiden |
| :--- | :--- |
| NibeGW eller Modbus via [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) | **NibeGW / Modbus** |
| [myUplink](https://www.home-assistant.io/integrations/myuplink/) | **myUplink** |
| Osäker | **Auto** |

NibeGW är en liten gateway på pumpens RS485. Bygget och portarna (lyssna 9999, läs 9999, skriv 10000) står hos Home Assistant och i [ESPHome NibeGW](https://github.com/elupus/esphome-nibe). myUplink kräver Premium (*Ändra inställningar*) om NibePilot ska få skriva kurva och varmvatten.

## S-pumpar och andra med Modbus TCP

S-serien (S1155, S1255, S2125 och liknande) och en del SMO/VVM har **Modbus TCP** i pumpen. Den vägen ger fler värden än myUplink: värmekurva, stopp av värme, stopp av tillsats, tillåt värme och köldbärare.

1. Slå på Modbus TCP i pumpen. Nibe beskriver det i dokument M12676.
2. I Home Assistant: lägg till [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) och välj Modbus, adressen `tcp://pumpens-ip`.
3. Aktivera entiteterna som i avsnittet nedan. De heter med register, som på NibeGW.
4. I NibePilot väljer du **NibeGW / Modbus** och kör **Sök & fyll i automatiskt**.

Samma steg gäller varje pump som redan har Modbus TCP, inte bara S-serien. myUplink kan ligga kvar för annat, men styrningen och de extra registren kommer från Modbus-entiteterna.

## Två borrhål

I startguiden, och under **System**, väljer du **Antal borrhål**: 1 eller 2. Med två hål visas båda temperaturerna på flödesschemat, in och ut.

Hål 1 är pumpens BT10 och BT11. Hål 2 är ofta en egen givare i Home Assistant, inte ett standardregister. Peka ut den under **System & Entiteter** när valet står på 2. Ligger båda hålen på samma slinga räcker ett givarepar, och då lämnar du valet på 1.

## 2. Slå på entiteterna i Home Assistant

Nibe-integrationerna skapar många entiteter avstängda. NibePilot kan bara se dem som är på.

1. **Inställningar → Enheter och tjänster → Nibe Heat Pump** (eller **myUplink**) → din pump.
2. Under **Diagnostik** och **Konfiguration**, öppna **entiteter som inte visas**.
3. Aktivera givarna och reglagen i listan nedan. På NibeGW heter de ofta med register, till exempel `sensor.bt1_outdoor_temperature_40004`. På myUplink heter de som i appen, till exempel `Current outd temp (BT1)` och `comfort mode`.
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

Den fullständiga NibeGW-listan med namn och `entity_id` finns i [DOCS.md](../nibepilot/DOCS.md). Ta inte medeltemperaturen på BT1, och ta inte kylans framledning som värmens börvärde.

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
| Effektmätare hus | Tibber Pulse, HomeWizard P1, Shelly 3EM, i W eller kW | Effektvakt |
| CO₂ och fukt | Givare i frånluftshus eller hus med FLM | Fläkt |
| Bortaläge | En `input_boolean` eller switch som är på när ni är bortresta | Bortaläge |

Elpris kan också hämtas utan sensor, antingen med en Tibber-token under Elpris eller via elprisetjustnu.se för SE1–SE4. Koordinater för väder ställs under System om du väljer SMHI/Open-Meteo.

## 5. Se att det lever, sedan Skarp drift

Stå kvar i **Simulering**. Översikten ska visa ute, framledning, varmvatten och elpris. Beslutsloggen skriver vad NibePilot *skulle* göra. Inget skickas till pumpen.

När du slår på **Skarp drift** kan du kryssa i **Rensa beslutsloggen**. Då töms loggen och den nya körningen börjar på en tom lista. Kryssar du inte i rutan ligger den gamla loggen kvar.

När det ser rätt ut: slå på en modul i taget, till exempel inomhus eller elpris, och läs loggen ett tag. **Skarp drift** frågar om bekräftelse. Första gången sparas pumpens kurva, offset, varmvattenläge och värmespärr. Paus, simulering och **Återställ pumpens ursprung** lägger tillbaka den.

Kör du NibePi samtidigt, pausa den styrningen först. Då skriver inte två system till samma register.

På myUplink kan det gå upp till 15 minuter mellan vanliga skrivningar. En grön prick som inte byter värde direkt efter Skarp drift är oftast det skyddet.
