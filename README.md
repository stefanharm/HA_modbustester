# Modbus RTU Tester für Home Assistant

Home-Assistant-Add-on mit einer Weboberfläche zum Testen eines USB-Modbus-RTU-Adapters:
einzelne Register lesen und schreiben, Busverkehr in Hex ansehen und ganze
Registerlisten aus CSV oder Excel auf einmal prüfen.

## Installation

1. In Home Assistant: **Einstellungen → Add-ons (Apps) → Add-on Store**.
2. Oben rechts im Menü (⋮) **Repositories** öffnen und diese URL hinzufügen:
   `https://github.com/stefanharm/HA_modbustester`
3. *Modbus RTU Tester* auswählen, **Installieren**, dann **Starten**.
4. **In Seitenleiste anzeigen** einschalten oder *Web-UI öffnen*.

Die Bedienung ist in [modbus_tester/DOCS.md](modbus_tester/DOCS.md) beschrieben.

## Lokal ohne Home Assistant starten

```bash
cd modbus_tester
pip install -r requirements.txt
python app/main.py   # dann http://localhost:8099 öffnen
```
