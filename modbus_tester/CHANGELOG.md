# Changelog

## 0.4.2

- *Pausieren* stoppt jetzt **alle** Modbus-Hubs in Home Assistant, nicht nur `modbus_tester`. Die Hub-Namen werden aus den YAML-Dateien der HA-Konfiguration gelesen. Vorher lief ein eigener Hub weiter und hielt den Port belegt, obwohl die Leiste „PAUSIERT“ zeigte.
- Nutzt HA den Adapter wieder (z.B. nach HA-Neustart), trennt sich der Tester automatisch.
- Aus *Pausieren* wird der **Wartungsmodus**: Er bleibt an, bis du ihn beendest, auch nach einem Neustart von Home Assistant oder des Add-ons. Startet HA Modbus wieder, stoppt der Tester es innerhalb von 10 Sekunden erneut.
- Die letzten Verbindungseinstellungen (Port, Baudrate, Parität ...) werden gespeichert und beim Öffnen vorausgefüllt.

## 0.4.1

- Leiste *HA-Modbus* ist jetzt immer sichtbar. Hat das Add-on keinen Zugriff auf Home Assistant, steht dort warum, statt dass die Leiste fehlt.
- Versionsnummer oben neben dem Titel.

## 0.4.0

- Neu: Leiste **HA-Modbus** oben. *Pausieren* stoppt die Modbus-Verbindung von Home Assistant (Aktion `modbus.stop`), der Adapter ist sofort frei für den Tester, ohne HA-Neustart. *Wieder an* trennt den Tester und lädt Modbus in HA neu (`modbus.reload`).
- Verbinden, während HA den Adapter nutzt, bietet direkt *HA-Modbus pausieren und verbinden* an.
- *In HA schreiben* erweitert die Datei jetzt: vorhandene Register bleiben, gleiche Register (Slave, Typ, Adresse) werden aktualisiert. So können mehrere Geräte nacheinander übernommen werden.
- Fix: Knopf *Ports neu suchen* funktionierte nicht.

## 0.3.0

- Neu: **In Home Assistant übernehmen**. Funktionierende Register werden als Modbus-Konfiguration nach `/config/packages/modbus_tester.yaml` geschrieben (mit Vorschau und Sicherung der alten Datei). Das Add-on braucht dafür Schreibzugriff auf die HA-Konfiguration.
- Neue optionale Spalten `offset` und `einheit` (Wert = Rohwert × Faktor + Offset).

## 0.2.0

- Registerliste: jede Zeile hat jetzt ein Eingabefeld für den neuen Wert mit *Senden*- und *Lesen*-Knopf (Enter im Feld sendet auch). Filter *nur beschreibbare*. Einzeln gesendete Werte landen auch im CSV-Export.

## 0.1.0

- Erste Version: Einzeltest (lesen/schreiben), Busverkehr in Hex, Massentest aus CSV/Excel mit Export, Schalter für Adressbasis 0/1.
