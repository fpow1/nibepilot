# Anslut värmepumpen

NibePilot anropar inte Nibe eller myUplink själv. Den läser och skriver Home Assistant-entiteter. Välj samma anslutning i startguiden som du redan använder i Home Assistant. Steg för steg, inklusive husets givare: [manual.md](manual.md).

| Sätt | När | Var det sätts upp |
| :--- | :--- | :--- |
| **NibeGW** (UDP, lokalt) | F-serien med RS485, till exempel F1145, F1245, F1155, F1255, F370, F470, F750 | [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) → anslutning **NibeGW** |
| **Modbus TCP** | S-serien och SMO/VVM med nätverks-Modbus | Samma integration → **Modbus** |
| **myUplink** | Distans, eller när pumpen redan ligger i molnet | [myUplink](https://www.home-assistant.io/integrations/myuplink/). Skrivning kräver Premium (*Ändra inställningar*) |

## NibeGW

Pumpen måste ha Modbus 40-tillbehöret aktiverat. En gateway på RS485 svarar pumpen och skickar registren vidare med UDP till Home Assistant. Utan det svaret larmar pumpen.

Bygg gatewayen med ESPHome: [elupus/esphome-nibe](https://github.com/elupus/esphome-nibe). Home Assistant lyssnar på port **9999**, läser på **9999** och skriver på **10000**. Hela port- och `LOG.SET`-genomgången står i [Nibe Heat Pump-dokumentationen](https://www.home-assistant.io/integrations/nibe_heatpump/).

Hela gången, med portar och tabellerna över sensorer och reglage, står i [manualen](manual.md). Samma tabeller visas under **Dokumentation** på tillägget. Gå sedan till **NibePilot → System & Entiteter**, välj **NibeGW / Modbus** och klicka **Sök & fyll i Nibe-entiteter automatiskt**.

## Modbus

På S-serien slår du på Modbus TCP i pumpen (Nibe-dokument M12676) och lägger till integrationen med `tcp://pumpens-ip`. S-serien använder egna Modbus-register (`30001`–`30011`, `31029`, `31976`, `40018`, `40026`, `40030`, `40056`, `40697`), så välj din S-modell i NibePilot innan du kör auto-upptäckten – då kolliderar inte F- och S-register med samma nummer. RMU-40 över UDP gäller bara F-serien med NibeGW (S-serien använder RMU S40).

## myUplink

Lägg till Home Assistants [myUplink-integration](https://www.home-assistant.io/integrations/myuplink/) och välj **myUplink** i NibePilot. Upptäckten matchar integrationens namn (`Supply line (BT2)`, `comfort mode` inkl. svenska `Liten`/`Medel`/`Stor`/`3 timmar`, `Allow heating`, `current value` med enhet DM, `calculated_supply_climate_system_1` utan `maximum_allowable_*`), prioriterar `binary_sensor.*_alarm` framför `sensor.*_alarm_number`, och spärrar givarkalibreringar (som `BT12`) och kyl-offsets från kurvjustering, `EB101-BT28` från utetemp, `BT63` från elpatron samt `All sub units operating prio` från huvudprioritet.

Byter du mellan myUplink och NibeGW/Modbus senare räcker det att aktivera de nya entiteterna i Home Assistant och klicka **Sök & fyll i Nibe-entiteter automatiskt** i NibePilot — listan från HA hämtas om på nytt och pumpentiteterna byts ut automatiskt utan att röra husets givare.

Rutinmässiga skrivningar väntar minst 15 minuter. Sommarläge följer **Allow heating**, inte `op. mode`. RMU-40 över UDP används bara med NibeGW.

## Innan Skarp drift

Låt **Simulering** vara på och läs beslutsloggen. Första gången du slår på **Skarp drift** sparas pumpens nuvarande kurva, offset, varmvattenläge och värmespärr. Paus, simulering och avstängning lägger tillbaka den backupen. Ett aktivt larm, eller en larmgivare som inte svarar, pausar skrivningarna. En aktiv numerisk larmkod kan kvitteras för pågående händelse och nollställs automatiskt när larmet försvinner (binära `binary_sensor`-larm kan inte kvitteras). Ett avbrott i elpris eller väder styr inte pumpen på en påhittad kurva.
