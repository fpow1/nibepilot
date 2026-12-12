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
- **Optimerar efter elpris, väder och innetemperatur:** justerar kurvan lite i taget och lägger varmvattnet på billiga timmar.
- **Förklarar vad den gör:** beslutsloggen visar vad NibePilot ändrade, eller skulle ha ändrat, och varför.
- **Visar energi och kostnad:** kWh och kronor för pump, hus och elpatron, räknat från samma dag så att det går att jämföra.

NibePilot startar alltid i **Simulering** och skriver ingenting till pumpen förrän du själv slår på **Skarp drift**.

## Vad kan styras?

| Anslutning i Home Assistant | Pumpar | NibePilot kan |
| :--- | :--- | :--- |
| **NibeGW / MODBUS 40** (lokalt) | F-serien, t.ex. F1145, F1245, F1155, F1255, F370, F470, F750 | Övervaka **och styra** kurvjustering och varmvattenläge |
| **Modbus TCP** (lokalt) | S-serien, t.ex. S1155, S1255, S735, S2125, VVM S325 | Övervaka. Kurvjustering S1 (40031) kan styras som **beta** som du själv slår på |
| **myUplink** (moln) | F- och S-serien | **Övervaka.** Styrning av kurvjustering S1 finns som avstängd beta du själv slår på |

**En som styr.** Startguiden frågar vem som ska styra pumpen, och en etikett högst upp visar alltid om NibePilot styr, simulerar, är pausad eller bara övervakar. Har du myUplink styr du där och följer pumpen i NibePilot. Ändras kurvjusteringen utanför NibePilot medan den styr, pausar NibePilot där i 6 timmar.

**Automatiken** ändrar aldrig kurvlutning, stopptemperaturer, min/max framledning eller gradminuter. Värden utanför entitetens gränser avvisas, en ändring är högst 1 K, varje skrivning kontrolleras mot pumpen efteråt och det finns tak per dygn. Kurvlutning, stopptemperaturer och min/max framledning kan **du** ändra själv under *Värmekurva & Läge* (F-serien via NibeGW, Skarp drift), med bekräftelse och logg. Gradminuter skrivs aldrig.

## Kom igång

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

NibePilot shows how your Nibe heat pump works (live flow diagram, temperatures, degree minutes, run times, aux heater, borehole and multi-year history), optimises it by electricity price, weather and indoor temperature, explains every decision in a readable log, and shows energy and cost for pump, house and aux heater. It always starts in **Simulation** and writes nothing until you switch on **Active control**.

| Connection | Pumps | NibePilot can |
| :--- | :--- | :--- |
| **NibeGW / MODBUS 40** (local) | F-series | Monitor **and control** curve offset and hot water mode |
| **Modbus TCP** (local) | S-series | Monitor. Curve offset S1 (40031) can be controlled as an opt-in **beta** |
| **myUplink** (cloud) | F- and S-series | **Monitor.** Control of curve offset S1 is an opt-in beta, off by default |

**One controller per pump.** The wizard asks who controls the pump and a badge always shows it. With myUplink you control in myUplink and follow the pump in NibePilot. If the curve offset is changed outside NibePilot while it controls, NibePilot pauses there for 6 hours.

The **automation** never changes curve slope, stop temperatures, min/max supply or degree minutes; out-of-range values are rejected, one change is at most 1 K, every write is verified afterwards and there are daily caps. **You** can change curve slope, stop temperatures and min/max supply yourself under *Heating curve & mode* (F-series via NibeGW, Active control), with a confirmation and a log entry. Degree minutes are never written.

Install: add `https://github.com/fpow1/nibepilot` as an add-on repository, install **NibePilot**, open it from the sidebar and follow the setup wizard. Report bugs on [GitHub Issues](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml) with pump model, connection, version and the log. Support the project: [buy me a coffee ☕](https://buymeacoffee.com/S9awGNtJrJ).

## Utveckling / Development

Kör lokalt från mappen `nibepilot` med `python3 -m backend.main` (demoläge utan token). Tester körs från repo-roten: `python3 -m unittest discover -s tests`.
