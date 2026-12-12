<div align="center">

# NibePilot

**Home Assistant-tillägg för Nibe-värmepumpar**

Övervaka och styr värme, varmvatten och energianvändning direkt i Home Assistant.

[![MIT License](https://img.shields.io/github/license/fpow1/nibepilot?style=flat-square)](LICENSE)
[![Senaste commit](https://img.shields.io/github/last-commit/fpow1/nibepilot?style=flat-square)](https://github.com/fpow1/nibepilot/commits/main)

</div>

NibePilot ansluter via Home Assistants **Nibe Heat Pump**-integration (**NibeGW / MODBUS 40** för F-serie eller **Modbus TCP** för S-serie) eller **myUplink**. Tillägget startar i **Simulering** och skriver inget till pumpen förrän du aktiverar **Skarp drift**.

**Nytt i 1.9.16:** jämförbar energi och kostnad för hus och pump med nollställningsknapp, tydligare elpris och grafer på mobil. Se [versionshistoriken](nibepilot/CHANGELOG.md).

**Sedan 1.9.15 (säkerhet):** bara F-serien via NibeGW styr pumpen. S-serien och myUplink är bara övervakning tills registren är bekräftade på en riktig pump, och appen visar tydligt vad din anslutning klarar. NibePilot ändrar aldrig kurvlutning, stopptemperaturer, min/max framledning eller gradminuter. Hittar du ett fel: [rapportera det på GitHub](https://github.com/fpow1/nibepilot/issues/new?template=bug_report.yml).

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
