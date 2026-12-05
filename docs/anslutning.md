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

När integrationen är inne: aktivera sensorerna och reglagen i listan i [nibepilot/DOCS.md](../nibepilot/DOCS.md). Den listan visas också under **Dokumentation** på tillägget i Home Assistant. Gå sedan till **NibePilot → System & Entiteter**, välj **NibeGW / Modbus** och klicka **Sök & fyll i Nibe-entiteter automatiskt**.

## Modbus

På S-serien slår du på Modbus TCP i pumpen (Nibe-dokument M12676) och lägger till integrationen med `tcp://pumpens-ip`. Samma entitetslista och auto-upptäckt som för NibeGW. Register-id i entitetsnamnet gör matchningen träffsäker.

## myUplink

Lägg till Home Assistants [myUplink-integration](https://www.home-assistant.io/integrations/myuplink/) och välj **myUplink** i NibePilot. Upptäckten matchar integrationens namn (`Supply line (BT2)`, `comfort mode`, `Allow heating`, `current value` med enhet DM), inte femsiffriga Modbus-register.

Rutinmässiga skrivningar väntar minst 15 minuter. Sommarläge följer **Allow heating**, inte `op. mode`. RMU-40 över UDP används bara med NibeGW.

## Innan Skarp drift

Låt **Simulering** vara på och läs beslutsloggen. Första gången du slår på **Skarp drift** sparas pumpens nuvarande kurva, offset, varmvattenläge och värmespärr. Paus, simulering och avstängning lägger tillbaka den backupen.
