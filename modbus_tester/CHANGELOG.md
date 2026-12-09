# Changelog

## 0.3.0

- Neu: **In Home Assistant übernehmen**. Funktionierende Register werden als Modbus-Konfiguration nach `/config/packages/modbus_tester.yaml` geschrieben (mit Vorschau und Sicherung der alten Datei). Das Add-on braucht dafür Schreibzugriff auf die HA-Konfiguration.
- Neue optionale Spalten `offset` und `einheit` (Wert = Rohwert × Faktor + Offset).

## 0.2.0

- Registerliste: jede Zeile hat jetzt ein Eingabefeld für den neuen Wert mit *Senden*- und *Lesen*-Knopf (Enter im Feld sendet auch). Filter *nur beschreibbare*. Einzeln gesendete Werte landen auch im CSV-Export.

## 0.1.0

- Erste Version: Einzeltest (lesen/schreiben), Busverkehr in Hex, Massentest aus CSV/Excel mit Export, Schalter für Adressbasis 0/1.
