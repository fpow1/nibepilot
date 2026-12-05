# NibePilot

Fristående Home Assistant-tillägg för Nibe-värmepumpar. Elpris, väder, innetemperatur och varmvatten styrs i sidomenyn via Ingress, utan MQTT, Node-RED eller Plejd.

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
4. Koppla pumpen och välj anslutning i startguiden. Håll simulering på tills loggen ser rätt ut.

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
