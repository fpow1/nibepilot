# NibePilot – Dokumentation / Documentation

## Svenska

### Kom igång på 2 minuter
1. **Installera & Starta** tillägget och slå på **Visa i sidopanelen**.
2. Öppna **NibePilot** i Home Assistants sidomeny.
3. Följ **Startguiden**: välj pumptyp (*Bergvärme*, *Frånluft* eller *Luft/Vatten*), kompressortyp (*On/Off* eller *Inverter*), antal klimatsystem (`1–4`) samt ditt elområde (`SE1–SE4`, `NO1`, `DK1`, `FI`), och klicka **Sök & fyll i automatiskt**.
4. Kontrollera under **System & Entiteter** att dina viktigaste givare har gröna live-värden (`●`), framför allt:
   - `BT1` Utetemperatur (`40004`), `BT2` Framledning (`40008`), `BT3` Retur (`40012`)
   - `BT7` Varmvatten Topp (`40013`), `BT6` Varmvatten Laddning (`40014`)
   - `Gradminuter` (`43005`) och skrivbar `Kurvjustering S1` (`47011`)

### Simuleringsläge vs Skarp drift
- **Simuleringsläge (standard):** Läser alla riktiga givare, elpriser och väderprognoser men skriver **inget** till värmepumpen. Perfekt för att verifiera beräkningar och beslutslogg första dygnet.
- **Skarp drift:** Skriver beräknade värden till Home Assistant (med inbyggt State-Diff-skydd så identiska värden aldrig skrivs i onödan).
- **OBS om du kör NibePi samtidigt:** Pausa eller stäng av motsvarande reglering i NibePi innan du slår på *Skarp drift* i NibePilot, så inte två system skriver till samma Nibe-register samtidigt.

---

## English

### Quick Start
1. **Install & Start** the add-on and enable **Show in sidebar**.
2. Open **NibePilot** from the Home Assistant sidebar.
3. Complete the **Setup Wizard** (heat pump type, compressor type, `1–4` climate systems, price area) and click **Auto-Discover Nibe Entities**.
4. Keep **Simulation Mode** enabled for a few hours while checking **Diagnostics & Log**, then switch to **Active Control** at the top once everything looks right.
