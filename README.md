<div align="center">

# NibePilot

**Home Assistant-tillägg för Nibe-värmepumpar**

Övervaka och styr värme, varmvatten och energianvändning direkt i Home Assistant.

[![MIT License](https://img.shields.io/github/license/fpow1/nibepilot?style=flat-square)](LICENSE)
[![Senaste commit](https://img.shields.io/github/last-commit/fpow1/nibepilot?style=flat-square)](https://github.com/fpow1/nibepilot/commits/main)

</div>

NibePilot ansluter via Home Assistants **Nibe Heat Pump**-integration (**NibeGW / MODBUS 40** för F-serie eller **Modbus TCP** för S-serie) eller **myUplink**. Tillägget startar i **Simulering** och skriver inget till pumpen förrän du aktiverar **Skarp drift**.

**Nytt i 1.9.13:** mätt elpatron- och förbrukningsöverblick (vecka/månad/6 månader/år) med kostnad i kronor och jämförelse med föregående period, elpatronen som diagramserie med händelselogg, och en blänkare för inaktiva entiteter i System & Entiteter. COP är utrett men inte implementerat ännu (S-seriens register 1577/1585/2166 är bekräftade i Nibes officiella M12676EN, men live-närvaro per modell/firmware är overifierad — planeras i 1.9.14).

<p align="center">
  <img src="screenshots/01_oversikt.png" alt="NibePilot – översikt" width="900">
</p>

## Installera

1. Öppna **Inställningar → Tillägg → Tilläggsbutik → ⋮ → Arkiv**.
2. Lägg till `https://github.com/fpow1/nibepilot`.
3. Installera och starta **NibePilot**.

## Dokumentation

- [Kom igång och manual](docs/manual.md)
- [Anslutning: NibeGW, Modbus TCP och myUplink](docs/anslutning.md)
- [Modellmatris & registeröversikt](docs/modellmatris.md)
- [Moduler och funktioner](docs/moduler.md)
- [Entitetsguide](nibepilot/DOCS.md)
- [Versionshistorik](nibepilot/CHANGELOG.md)

## Utveckling

Kör lokalt från mappen `nibepilot` med `python3 -m backend.main`. Tester körs från repo-roten: `python3 -m unittest discover -s tests -v`.

## Stöd projektet

NibePilot är gratis och öppen källkod. [Bjud gärna på en kaffe ☕](https://buymeacoffee.com/s9awgntjrj).
