<div align="center">

# NibePilot

**Home Assistant-tillägg för Nibe-värmepumpar · Home Assistant add-on for Nibe heat pumps**

Följ, förstå och optimera din värmepump direkt i Home Assistant.

[![MIT License](https://img.shields.io/github/license/fpow1/nibepilot?style=flat-square)](LICENSE)
[![Senaste commit](https://img.shields.io/github/last-commit/fpow1/nibepilot?style=flat-square)](https://github.com/fpow1/nibepilot/commits/main)

</div>

> **Beta under utveckling.** NibePilot byggs på fritiden för en egen F1245 (bergvärme), som är den enda pump som kan testas på riktigt. Allt annat bygger på användarnas återkoppling. Utvecklingen görs med hjälp av AI.

<p align="center">
  <img src="screenshots/01_oversikt.png" alt="NibePilot – översikt" width="900">
</p>

## Vad gör NibePilot?

- **Visar hur pumpen jobbar:** flödesschema i realtid, temperaturer, gradminuter, drifttider, elpatron, borrhål och historik i flera år.
- **Optimerar efter elpris, väder och innetemperatur:** justerar kurvan lite i taget (med valbart vädrings- och chockfallsskydd samt elpatronvakt) och lägger varmvattnet på billiga timmar.
- **Förklarar vad den gör:** beslutsloggen visar vad NibePilot ändrade, eller skulle ha ändrat, och varför.
- **Visar energi och kostnad:** kWh och kronor för pump, hus och elpatron, räknat från samma dag så att det går att jämföra.
- **Rapport i Home Assistant:** varje vecka eller månad en avisering med siffrorna för perioden och vad NibePilot gjorde. Kan stängas av.

NibePilot startar alltid i **Simulering** och skriver ingenting till pumpen förrän du själv slår på **Skarp drift**.

## Vad kan styras?

| Anslutning i Home Assistant | Pumpar | Simulering | För att NibePilot ska styra |
| :--- | :--- | :--- | :--- |
| **NibeGW / MODBUS 40** (lokalt) | F-serien, t.ex. F1145, F1245, F1155, F1255, F370, F470, F750 | Ja, alla | **Ingen beta.** Välj Skarp drift. Styr kurvjustering och varmvattenläge |
| **Modbus TCP** (lokalt) | S-serien, t.ex. S1155, S1255, S735, S2125, VVM S325 | Ja, alla | Slå på **S-betan** och välj Skarp drift. Styr bara kurvjustering S1 (40031) |
| **myUplink** (moln) | F- och S-serien | Ja, alla | NibePilot kollar om myUplink tar emot ändringar för din pump (beror på modell och ibland abonnemang). Går det: ett klick slår på **myUplink-betan**, sedan Skarp drift. Styr bara kurvjustering S1 |

**Simulering** fungerar för alla pumpar och anslutningar, utan beta. NibePilot räknar och skriver i loggen vad den skulle ha gjort, men skriver inget till pumpen.

**En som styr.** Startguiden frågar vem som ska styra pumpen, och en etikett högst upp visar alltid om NibePilot styr, simulerar, är pausad eller bara övervakar. Har du myUplink styr du där och följer pumpen i NibePilot. Ändras kurvjusteringen utanför NibePilot medan den styr, pausar NibePilot där i 45 minuter (eller tills värdet är tillbaka) och skickar en avisering i Home Assistant.

**Automatiken** ändrar aldrig kurvlutning, stopptemperaturer, min/max framledning eller gradminuter. Värden utanför entitetens gränser avvisas, en ändring är högst 1 K, varje skrivning kontrolleras mot pumpen efteråt och det finns tak per dygn. Kurvlutning, stopptemperaturer och min/max framledning kan **du** ändra själv under *Värmekurva & Läge* (F-serien via NibeGW, Skarp drift), med bekräftelse och logg. Gradminuter skrivs aldrig.

**Driftläge Auto rekommenderas.** Låt pumpen stå i *Auto* (meny 4.2 på F-serien). Då stoppar den själv värmen vid stopptemperaturen. Därför har NibePilot inget eget Sommarläge längre.

**Vilken anslutning?** F-pump: NibeGW/MODBUS 40 om du kan. S-pump: Modbus TCP (meny `7.5.9` i pumpen). myUplink bara om inget lokalt går, eftersom den går via molnet, är långsammare och skrivningar kan kräva Premium.

**Vilka pumpar är kartlagda?** Alla modeller i startguiden har register från Home Assistants egna registerfiler (yozik04/nibe 2.27.0) och NIBE:s Modbus-dokument. På riktig pump bekräftat: **F1245** (NibeGW, läsning och styrning), **F750** (NibeGW, läsning och styrning) och registren för **VVM S325** (registerexport). Delvis bekräftat av användare: F370, S735, S1256 och F2120 via myUplink. Övriga bygger bara på dokumentation. Hela tabellen med källa per modell: [manualen](docs/manual.md#vilka-pumpar-är-kartlagda-och-på-vilken-dokumentation).

## Kom igång

[![Lägg till NibePilot i Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Ffpow1%2Fnibepilot)

*1-klicksgenväg via My Home Assistant (eller lägg till manuellt i steg 2 nedan).*

1. Koppla in pumpen i Home Assistant med [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) (NibeGW eller Modbus TCP) eller [myUplink](https://www.home-assistant.io/integrations/myuplink/), och slå på entiteterna. Listan finns i [manualen](docs/manual.md).
2. I Home Assistant: **Inställningar → Tillägg → Tilläggsbutik → ⋮ → Arkiv**, lägg till `https://github.com/fpow1/nibepilot`.
3. Installera och starta **NibePilot** och slå på **Visa i sidopanelen**.
4. Öppna NibePilot. Startguiden frågar efter pumpmodell, anslutning och elområde och hittar entiteterna åt dig.
5. Låt den gå i **Simulering** ett dygn och läs beslutsloggen. Ser det rätt ut kan du slå på **Skarp drift**.

## Hittat ett fel?

Rapportera det på [GitHub Issues](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml). Skriv pumpmodell, anslutning (NibeGW, Modbus TCP eller myUplink) och NibePilot-version, och klistra in loggen från **Diagnostik och logg**. Då samlas allt på ett ställe och kan rättas.

## Dokumentation

- [Manual: kom igång, entiteter och husets givare](docs/manual.md)
- [Anslutning: NibeGW, Modbus TCP och myUplink](docs/anslutning.md)
- [Modeller och register](docs/modellmatris.md)
- [Moduler och funktioner](docs/moduler.md)
- [Versionshistorik](nibepilot/CHANGELOG.md)

## Stöd projektet

NibePilot är gratis och öppen källkod. Utvecklingen görs med hjälp av AI, och det kostar både tid och pengar. Vill du stötta arbetet kan du [bjuda på en kaffe ☕](https://buymeacoffee.com/S9awGNtJrJ).

---

## English

**Beta, under development.** NibePilot is built in spare time for the author's own F1245 (ground source), the only pump it can be tested on. Everything else relies on users' feedback. It is developed with the help of AI.

NibePilot shows how your Nibe heat pump works (live flow diagram, temperatures, degree minutes, run times, aux heater, borehole and multi-year history), optimises it by electricity price, weather and indoor temperature (including an optional draft & open-window guard and smart aux-heater guard), explains every decision in a readable log, shows energy and cost for pump, house and aux heater, and sends a weekly or monthly summary to Home Assistant. It always starts in **Simulation** and writes nothing until you switch on **Active control**.

| Connection | Pumps | Simulation | For NibePilot to control |
| :--- | :--- | :--- | :--- |
| **NibeGW / MODBUS 40** (local) | F-series | Yes, all | **No beta.** Choose Active control. Controls curve offset and hot water mode |
| **Modbus TCP** (local) | S-series | Yes, all | Switch on the **S beta** and choose Active control. Curve offset S1 (40031) only |
| **myUplink** (cloud) | F- and S-series | Yes, all | NibePilot checks whether myUplink accepts changes for your pump (depends on the model and sometimes a subscription). If so: one click switches on the **myUplink beta**, then Active control. Curve offset S1 only |

**Simulation** works for every pump and connection, no beta needed: NibePilot logs what it would have done and writes nothing.

**One controller per pump.** The wizard asks who controls the pump and a badge always shows it. With myUplink you control in myUplink and follow the pump in NibePilot. If the curve offset is changed outside NibePilot while it controls, NibePilot pauses there for 45 minutes (or until the value is back) and sends a Home Assistant notification.

The **automation** never changes curve slope, stop temperatures, min/max supply or degree minutes; out-of-range values are rejected, one change is at most 1 K, every write is verified afterwards and there are daily caps. **You** can change curve slope, stop temperatures and min/max supply yourself under *Heating curve & mode* (F-series via NibeGW, Active control), with a confirmation and a log entry. Degree minutes are never written.

**Auto operating mode is recommended.** Leave the pump in *Auto* (menu 4.2 on F-series): it stops heating itself at the stop temperature, so NibePilot no longer has a separate summer mode. **Which connection?** F-series: NibeGW/MODBUS 40 if you can. S-series: Modbus TCP (menu `7.5.9` on the pump). myUplink only if nothing local works: it goes through the cloud, is slower and writes may need Premium. **Which pumps are mapped?** Every model in the wizard uses registers from Home Assistant's own register files (yozik04/nibe 2.27.0) and NIBE's Modbus documents. Confirmed on a real pump: **F1245** (NibeGW, read and control), **F750** (NibeGW, read and control) and the **VVM S325** registers (register export). Partly confirmed by users: F370, S735, S1256 and F2120 via myUplink. The rest rely on documentation only. Full table with the source per model: [manual](docs/manual.md#vilka-pumpar-är-kartlagda-och-på-vilken-dokumentation).

[![Add NibePilot to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Ffpow1%2Fnibepilot)

Install: click the badge above (or add `https://github.com/fpow1/nibepilot` as an add-on repository), install **NibePilot**, open it from the sidebar and follow the setup wizard. Report bugs on [GitHub Issues](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml) with pump model, connection, version and the log. Support the project: [buy me a coffee ☕](https://buymeacoffee.com/S9awGNtJrJ).

## Utveckling / Development

Kör lokalt från mappen `nibepilot` med `python3 -m backend.main` (demoläge utan token). Tester körs från repo-roten: `python3 -m unittest discover -s tests`.
