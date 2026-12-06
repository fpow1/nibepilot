# NibePilot

Fristående Home Assistant-tillägg för 21 Nibe-modeller i F- och S-serien (bergvärme, frånluft och luft/vatten). Elpris, väder, innetemperatur, dubbla elmätare, varmvatten och tidsstyrt bortaläge med automatisk förvärmning styrs i sidomenyn via Ingress, utan MQTT, Node-RED eller Plejd. Stöd för automatiskt ljust/mörkt tema samt flerårig borrhåls- och energihistorik med CSV-export.

Pumpen kopplas in med Home Assistants egna integrationer: [Nibe Heat Pump](https://www.home-assistant.io/integrations/nibe_heatpump/) (NibeGW eller Modbus) eller [myUplink](https://www.home-assistant.io/integrations/myuplink/). NibePilot pratar bara med de entiteterna.

Vid första start är alla moduler avstängda och läget är **Simulering**. Inget skrivs till pumpen förrän du själv slår på **Skarp drift**.

## Skärmdumpar

| Översikt | Värmekurva |
| :---: | :---: |
| ![Översikt](screenshots/01_oversikt.png) | ![Värmekurva](screenshots/02_varmekurva.png) |

| Inomhus | Elpris |
| :---: | :---: |
| ![Inomhusreglering](screenshots/03_inomhus.png) | ![Elpris](screenshots/04_elpris.png) |

| Varmvatten / VV-AI | Rådgivare & Besparing |
| :---: | :---: |
| ![VV-AI](screenshots/05_varmvatten_vvai.png) | ![Rådgivare & Besparing](screenshots/06_radgivare.png) |

## Installera

1. **Inställningar → Tillägg → Tilläggsbutik → ⋮ → Arkiv**.
2. Lägg till `https://github.com/fpow1/nibepilot`.
3. Installera **NibePilot**, slå på **Visa i sidopanelen** och starta.
4. Välj din Nibe-modell och anslutning i startguiden, lägg vid behov till husets elmätare och pumpens elmätare (t.ex. Tibber Pulse + Shelly 3EM / inbyggd EM), och håll simulering på tills loggen ser rätt ut.

## Dokumentation

- [Manual: koppla in pumpen och husets enheter](docs/manual.md)
- [Anslutning: NibeGW, Modbus och myUplink](docs/anslutning.md)
- [Moduler, beräkningar och skillnad mot NibePi](docs/moduler.md)
- [Entitetslista i tillägget](nibepilot/DOCS.md) (samma text som under Dokumentation i Home Assistant)
- [Versionshistorik](nibepilot/CHANGELOG.md)

## Köra lokalt

```bash
cd nibepilot
python3 -m backend.main
```

Öppna `http://localhost:8099`. Tester: `python3 -m unittest discover -s tests -v` från repo-roten.

## Stöd projektet

NibePilot är helt gratis och öppen källkod. Om tillägget hjälper dig att spara pengar eller tid får du gärna [☕ bjuda på en kaffe](https://buymeacoffee.com/s9awgntjrj).
