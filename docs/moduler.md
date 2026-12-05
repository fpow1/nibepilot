# Moduler och beräkningar

Anslutning och vilka entiteter som ska vara på: [anslutning.md](anslutning.md). Checklista register för register: [nibepilot/DOCS.md](../nibepilot/DOCS.md).

## Pumpar som vyn anpassar sig efter

Startguiden döljer fält som inte gäller anläggningen.

- **Bergvärme** (F1145, F1245, F1155, F1255, S1155, S1255, valfri FLM): borrhål, BT10/BT11 och GP2.
- **Frånluft** (F370, F470, F730, F750, S735): frånluftskanal och fliken Ventilation.
- **Luft/vatten** (F2040, F2120, S2125 + VVM/SMO): utedel och förångare BT16.
- **On/Off** läser kompressorstatus `43427`. **Inverter** visar frekvens `43136` i Hz.
- **1–4 klimatsystem** och valfri virtuell RMU-40 (`10060–10360` eller NibeGW UDP).
- **Sommarläge** stänger värme via Allow heating `47371`. **Bortaläge** sänker kurvan.

## Inomhus och gradminuter

Kurvbidraget räknas på ett 15-minuters medel av rumsgivaren, så en öppen dörr inte startar kompressorn:

$$\Delta_{\text{inne}} = (T_{\text{mål}} - T_{\text{inne}}) \cdot \text{förstärkning}$$

Dödzon är oftast `±0.2 °C`. Ligger rummet `+0.4 °C` över mål lyfts gradminuterna tillbaka mot startnivå (standard `-60`). Vid `+0.8 °C`, till exempel braskamin, sätts gradminuterna till `+100` så kompressorn stannar.

## Väder

Prognos kommer från SMHI/Open-Meteo (koordinater, ingen nyckel, inklusive sol i `W/m²`) eller från en `weather.*`-entitet. Prognosen kalibreras mot utegivaren BT1.

Kurvfaktorn följer Nibes kurva (`47007`):

$$\text{kurvfaktor} = \frac{\text{kurva} \cdot 1.2 / 10}{(\text{kurva} / 10) + 1}$$

Vindkyla använder samma formel som NibePi:

$$T_{\text{köldeffekt}} = 13.12 + 0.6215 \cdot T - 13.956 \cdot v^{0.16} + 0.48669 \cdot T \cdot v^{0.16}$$

Stark sol på dagen sänker kurvan i förväg.

## Elpris

Kvartspris och timpris läses från Nord Pool, Tibber eller Energi Data Service i Home Assistant, från Tibber API, eller från elprisetjustnu.se (`SE1–SE4`).

- **Smart Trading** delar dygnet i fem nivåer, från mycket billigt till mycket dyrt.
- **Egna gränser** är fasta `kr/kWh`.
- **Hybrid** kör trading, och dina gränser vinner vid extrempris.

Elnätets höglastavgift (till exempel vardagar 06–22) läggs på både värme och varmvatten. Effektvakt läser Tibber Pulse, HomeWizard P1, Shelly 3EM eller liknande, i W eller kW. När huset når taket sänks kurvan och varmvattenladdning pausas. Värme tittar 14 timmar framåt och varmvatten 7. Saknas färska priser blir pristillägget `0`.

## Säkerhet, backup och rådgivare

Varje skrivning går genom en gemensam kontroll: bara kända register, ett system åt gången (så NibePi och NibePilot inte skriver samtidigt), valfritt maxsteg per skrivning, block vid larm `45001`, och avvisning av Nibes felvärde `-3276.8`. Första steget in i **Skarp drift** sparar pumpens värden. Paus, simulering, omstart och knappen **Återställ pumpens ursprung** skriver tillbaka den backupen. Saknas backupen återställs grundkurva, normalt varmvatten, period 20 och värme på.

Rådgivaren visar anläggningshälsa 0–100, kompressorcykler mot verklig start-GM `47206`, energiklass och en skala för vad en grad kostar. Elpatronvakten stoppar kurvhöjningar när gradminuterna närmar sig tillsatsstart och det inte är extremkyla.

## Varmvatten

Båda lägena har duschvakt och ett golv på BT7.

1. **VV-AI** lär sig 168 timmar från tapp på BT6, ignorerar laddning och stilleståndsförlust, och lägger de två billigaste timmarna före varje dusch. Under komfortgolvet (till exempel 42 °C) laddas beredaren direkt.
2. **Fem prisnivåer** sätter Ekonomi, Normal, Lyx eller vila direkt från elpriset.

## Fläkt

För frånluft och FLM. Hastighet följer CO₂, fuktökning vid dusch, och sänks vid sträng kyla och låg kompressorfrekvens.

## Mot NibePi

| | NibePi | NibePilot |
| :--- | :--- | :--- |
| Plattform | Node-RED, MQTT | Home Assistant-tillägg |
| Plejd | Via MQTT | Ingår inte |
| VV-AI, elpris, väder, gradminuter | Ja | Samma grund, plus elpatronvakt |
| Frekvenslås, olja/ved, pool | Ja | Ingår inte |
| Fläkt | Rå procent | Nibes egna fläktsteg |

## Register som auto-upptäckt letar efter

Temperaturer: ute `40004`, fram S1 `40008`, retur `40012`, beräknad fram `43009`, köldbärare `40015`/`40016`, frånluft `40025`/`40026`, förångare `40020`, varmvatten `40013`/`40014`.

Drift: gradminuter `43005`, kompressor `43427` eller `43136`, GP1 `43437`, GP2 `43439`, tillsats `43084`, prio `43086`.

Styrning: kurva `47007`, offset S1/S2 `47011`/`47010`, varmvattenläge `47041`, tillfällig lyx `48132`, period `47134`, sommarläge `47371`.

Den exakta listan med Home Assistant-namn för NibeGW står i [DOCS.md](../nibepilot/DOCS.md).
