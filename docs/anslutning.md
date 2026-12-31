# Anslut värmepumpen

NibePilot anropar inte Nibe eller myUplink själv. Den läser och skriver Home Assistant-entiteter. Välj samma anslutningsprofil i startguiden som du redan använder i Home Assistant (**NibeGW / MODBUS40**, **Modbus TCP** eller **myUplink**). Steg för steg, inklusive husets givare: [manual.md](manual.md). Vilken anslutning du ska välja och vilka pumpar som är kartlagda på vilken dokumentation: [manualen](manual.md#vilken-anslutning-ska-jag-välja). Modellmatris och verifierade källor: [modellmatris.md](modellmatris.md).

| Sätt | När | Var det sätts upp | NibePilot kan |
| :--- | :--- | :--- | :--- |
| **NibeGW / MODBUS40** (UDP, lokalt) | F-serien med RS485/RCU, till exempel F1145, F1245, F1155, F1255, F370, F470, F750 | [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) → anslutning **NibeGW** | Övervaka och styra |
| **Modbus TCP** (S-serie, lokalt) | S-serien och SMO S40 / VVM S med inbyggd nätverks-Modbus (port `502`, M12676) | Samma integration → **Modbus** (`tcp://pumpens-ip`) | Övervaka. Kurvjustering S1 med S-betan (av från början) |
| **myUplink** (moln / distans) | F- & S-serie via molnet | [myUplink](https://www.home-assistant.io/integrations/myuplink/) | Övervaka. Kurvjustering S1 som beta (av från början) |

> **Separat anslutningsprofil & fail-closed:** NibePilot blandar aldrig F-serieregister, S-seriens Modbus TCP-register och myUplink-namn. Kör du **Anpassad modell (`custom`)** med **Auto-serie** måste du välja `F-serie` eller `S-serie` för lokal NibeGW/Modbus TCP — annars förblir profilen overifierad (`0` HA-skrivningar).

## NibeGW

Pumpen måste ha Modbus 40-tillbehöret aktiverat. En gateway på RS485 svarar pumpen och skickar registren vidare med UDP till Home Assistant. Utan det svaret larmar pumpen.

Bygg gatewayen med ESPHome: [elupus/esphome-nibe](https://github.com/elupus/esphome-nibe). Home Assistant lyssnar på port **9999**, läser på **9999** och skriver på **10000**. Hela port- och `LOG.SET`-genomgången står i [Nibe Heat Pump-dokumentationen](https://www.home-assistant.io/integrations/nibe_heatpump/).

Hela gången, med portar och tabellerna över sensorer och reglage, står i [manualen](manual.md). Samma tabeller visas under **Dokumentation** på tillägget. Gå sedan till **NibePilot → System & Entiteter**, välj **NibeGW / MODBUS40 (F-serie)** och klicka **Sök & fyll i Nibe-entiteter automatiskt**.

### Virtuell RMU-40 i ESPHome (valfritt)

NibePilot har ingen egen virtuell RMU-40-spegling längre (borttagen i 1.9.53). Vill du att pumpen själv ska visa en rumstemperatur från Home Assistant kan du konfigurera `nibegw`s inbyggda virtuella RMU-40 direkt i ESPHome (verifierat exempel från användarkonfiguration):

```yaml
nibegw:
  acknowledge:
    - MODBUS40
    - RMU40_S4
    - RMU40_S1

climate:
  - platform: nibegw
    name: "Rumsenhet S1"
    system: 1
    sensor: inne_temp

sensor:
  - platform: homeassistant
    id: inne_temp
    entity_id: sensor.median_temp_inomhus
```

> **Varning mot dubbel innekompensering:** Kör du NibePilots inomhusreglering ska pumpens **rumsgivarfaktor** (`47402`) stå på **`0`** (bara visning) eller **rumsgivarstyrning** (`47394`) stå på **Från**. Annars kompenserar pumpen och NibePilot samtidigt för innetemperaturen — och när rumsgivarstyrningen är på spärrar NibePilot dessutom sina kurvjusteringar mot den zonen för att undvika krock.

## Modbus TCP (S-serie)

**Rekommenderat för S-serien om du vill att NibePilot ska styra.** Modbus TCP går lokalt i ditt nätverk: snabbt, fungerar utan internet, kostar inget och kräver ingen extra hårdvara. myUplink låter bara ibland NibePilot ändra något, beroende på modell, tillverkare och abonnemang (se nedan).

**Steg för steg**

1. **Nätverk i pumpen.** Pumpen ska vara ansluten till ditt nätverk med kabel eller wifi (meny `5.2`, nätverksinställningar). Ge den gärna en fast IP-adress i routern, så att adressen inte byts.
2. **Slå på Modbus TCP i pumpen.** Meny `7.5.9` (*Modbus TCP/IP*), port `502` (NIBE-dokument M12676). Skrivning via Modbus måste vara tillåten, annars kan inget ändras.
3. **Lägg till integrationen i Home Assistant.** *Inställningar → Enheter och tjänster → Lägg till integration →* [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/). Välj **Modbus**, ange adressen `tcp://pumpens-ip:502` och välj din modell.
4. **Aktivera entiteterna.** Många är avstängda från början. Gå till integrationens entiteter, visa avstängda och aktivera minst utetemperatur, framledning, retur, varmvatten, gradminuter (`40012`), kurva S1 (`40027`) och kurvjustering S1 (`40031`).
5. **Välj i NibePilot.** I startguiden eller under *System & entiteter*: välj din S-modell och **Modbus TCP (S-serie)**, tryck **Sök & fyll i automatiskt** och **Spara**.
6. **Kör Simulering först.** Läs beslutsloggen ett par dygn. Vill du att NibePilot ska styra: slå på **S-betan** (*Testa styrning via Modbus TCP*) och välj **Skarp drift**. Bara kurvjustering S1 (`40031`) skrivs.

Har du redan myUplink kan den ligga kvar för appen i mobilen. Välj ändå **Modbus TCP** i NibePilot, så tas värden och styrning från de lokala entiteterna.

**Register.** S-serien använder egna Modbus-register: `30002` BT1, `30006` BT2, `30008` BT3, `30009`/`30010` BT7/BT6, `30011`/`30012` BT10/BT11, `31029` prio, `31976` larm, `40012` gradminuter, `40027` kurva S1, `40031` offset S1, `40057` VV-behov, `40698` mer varmvatten (källa: yozik04/nibe, samma filer som Home Assistant använder). Utan beta skriver NibePilot inget till S-serien. Välj din S-modell och **Modbus TCP (S-serie)** i NibePilot innan du kör auto-upptäckten, så kolliderar inte F- och S-register med samma nummer (se [modellmatris.md](modellmatris.md)). `hotwater_period` gäller bara F-serien med NibeGW. S-serien via Modbus TCP-betan styr bara kurvjustering S1 (`40031`) och styr inte varmvattnet (*Styrs av pumpen*).

## myUplink

> ⚠️ **Uppgradering från v1.9.7 — myUplink-användare med `connection_type: "auto"`:**
> Har du en S-serie-pump som du styr **enbart via myUplink** och har `"auto"` i configen? Då migreras `"auto"` vid uppgradering automatiskt till modellens standardanslutning, som för S-serien är **`modbus_tcp`** — inte myUplink.
> **Välj därför `myuplink` explicit i startguiden efter uppgraderingen**, annars blir dina myUplink-entiteter overifierade och inga skrivningar sker. Kör du redan `myuplink` explicit påverkas du inte.
>
> *Från 1.9.9: varningen ovan gäller inte längre om du redan har myUplink-entiteter ifyllda — migreringen känner igen dem (namnbaserade parametrar utan registernummer) och väljer `myuplink` automatiskt. Explicit val behövs bara om configen är helt tom på entiteter eller bara innehåller rena register-ID:n som `sensor.degree_minutes_40012`.*

Lägg till Home Assistants [myUplink-integration](https://www.home-assistant.io/integrations/myuplink/) och välj **myUplink** i NibePilot. Upptäckten matchar integrationens parameternamn (`Supply line (BT2)`, `comfort mode` inkl. svenska `Liten`/`Medel`/`Stor`/`3 timmar`, `Allow heating`, `current value` med enhet `DM`, `calculated_supply_climate_system_1` utan `maximum_allowable_*` samt verifierade S-serie-ID:n som S1256 `sensor.degree_minutes_40012` med enheten `DM`), prioriterar `binary_sensor.*_alarm` framför `sensor.*_alarm_number`, och spärrar givarkalibreringar (som `BT12`), kyl-offsets från kurvjustering, `EB101-BT28` från utetemp, `BT63` från elpatron, `40159`-switchar/`Hz` från `dm_start_heating` (dold som standard på inverter) samt `All sub units operating prio` från huvudprioritet. Overifierade eller felmappade skrivmål (inklusive förväxlade klimatsystem `S1`–`S4`) blockeras alltid fail-closed på serversidan.

Byter du mellan myUplink och NibeGW/Modbus senare räcker det att aktivera de nya entiteterna i Home Assistant och klicka **Sök & fyll i Nibe-entiteter automatiskt** i NibePilot — listan från HA hämtas om på nytt och pumpentiteterna byts ut automatiskt utan att röra husets givare.

Som standard skriver NibePilot ingenting via myUplink. Du ser allt i översikten, historiken och rådgivaren, men pumpen styrs av sina egna inställningar.

**Kan NibePilot styra via myUplink? Det kollar NibePilot själv (från 1.9.24).** myUplink släpper bara igenom ändringar på vissa punkter, och vilka beror på modell, tillverkare och ibland abonnemang (myUplink Premium). Home Assistants myUplink-integration gör en punkt till ett reglage (`number`) bara när molnet säger att den får ändras. När du väljer **myUplink** under *System & entiteter* letar NibePilot därför efter reglaget *Heating offset climate system 1* (punkt `3671` på S-serien, `47011` på F-serien) i Home Assistant. Det läses bara, inget ändras. Sedan visas ett av fyra besked:

- **Din pump tar emot kurvjustering S1 via myUplink:** knappen *Slå på myUplink-styrning (beta)* kopplar reglaget och slår på betan efter varningen. Ett klick.
- **Kurvjusteringen finns men är avstängd i Home Assistant:** aktivera entiteten under *Inställningar → Enheter och tjänster → myUplink → Entiteter* och ladda om sidan.
- **Bara övervakning via myUplink:** molnet erbjuder ingen ändringsbar kurvjustering för din pump. För styrning rekommenderas [Modbus TCP](#modbus-tcp-s-serie) på S-serien och [NibeGW](#nibegw) på F-serien.
- **Kunde inte kontrollera** (demoläge eller ingen kontakt): betan går att slå på som förut och stängs av automatiskt om pumpen inte tar värdet.

NibePilot ändrar aldrig värmekurva, min eller max framledning via myUplink. Punkterna finns (`3667` kurva, `3675` min och `3679` max framledning på S-serien), men det är inte bekräftat att molnet tar emot ändringar, och ett fel där stoppar värmen.

**Styrning via myUplink (beta, från 1.9.21).** Betan är avstängd från början och visar en varning innan den slås på. Då får NibePilot ändra **bara kurvjusteringen S1**, på F- och S-serien:

- bara om Home Assistant visar kurvjusteringen som ett reglage (`number`) med intervallet −10 till +10. Vissa pumpar tar emot ändringar utan abonnemang, andra kräver myUplink Premium;
- högst 1 K per ändring, högst 8 ändringar och 8 K per rullande 6 h (kurvan står kvar tills fönstret släpper), och högst 24 ändringar och 20 K per dygn (vid dygnstak återgång till grunden);
- varje ändring kontrolleras inom 10 minuter. Tar pumpen inte värdet stängs betan av automatiskt och det loggas;
- är *Smart prisanpassning* på i pumpen eller myUplink skriver NibePilot ingenting;
- ändras kurvjusteringen utanför NibePilot pausar den i 45 minuter (eller tills värdet är tillbaka) och skickar en avisering i Home Assistant.

Kontrollera Max och Min framledning S1 först. Ser något konstigt ut: *Diagnostik och logg → Ladda ner diagnostik* och rapportera på [GitHub](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml).

## Innan Skarp drift

Låt **Simulering** vara på och läs beslutsloggen. Första gången du slår på **Skarp drift** sparas pumpens nuvarande kurva, offset, varmvattenläge och värmespärr. Paus, simulering och **Återställ pumpens ursprung** lägger tillbaka den backupen. Vid omstart eller uppdatering av tillägget skrivs i stället din inställda grundförskjutning tillbaka. Skarp drift styr fullt ut på F-serien via NibeGW; på S-serien och via myUplink bara kurvjustering S1, och bara med respektive beta påslagen. Ett aktivt larm, eller en larmgivare som inte svarar, pausar skrivningarna. En aktiv numerisk larmkod kan kvitteras för pågående händelse och nollställs automatiskt när larmet försvinner (binära `binary_sensor`-larm kan inte kvitteras). Ett avbrott i elpris eller väder styr inte pumpen på en påhittad kurva.
