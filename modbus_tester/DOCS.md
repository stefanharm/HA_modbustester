# Modbus RTU Tester

Grafische Testoberfläche für einen USB-zu-Modbus-RTU-Adapter (RS485). Du kannst
einzelne Register lesen und schreiben und ganze Registerlisten aus CSV oder Excel
auf einmal prüfen.

## Bedienung

1. **Adressbasis** oben rechts: `ab 0` sendet die Adresse so, wie sie eingetragen
   ist. `ab 1` zieht vor dem Senden 1 ab (für Listen, die bei 1 anfangen zu zählen).
   Die Einstellung gilt für Einzeltest und Massentest.
2. **Verbindung:** Port wählen (am besten den Eintrag unter `/dev/serial/by-id/...`,
   der bleibt auch nach einem Neustart gleich), Baudrate, Parität, Stoppbits und
   Timeout einstellen, dann *Verbinden*.
3. **Einzeltest:** Slave-ID, Adresse, Typ und Datentyp wählen, dann *Lesen*. Zum
   Schreiben einen Wert eintragen und *Schreiben* zweimal klicken (Schutz gegen
   versehentliches Schreiben). Nach dem Schreiben wird der Wert zurückgelesen.
4. **Busverkehr:** zeigt jedes gesendete (TX) und empfangene (RX) Telegramm in Hex.

## Massentest (CSV oder Excel)

Lade eine `.csv` oder `.xlsx` hoch. Bei Excel wird das erste Tabellenblatt gelesen.
Die Kopfzeile darf auch unter einem Titel stehen. Spalten (Groß-/Kleinschreibung
egal, Reihenfolge egal):

| Spalte | Pflicht | Bedeutung | Beispiele |
|---|---|---|---|
| `adresse` | ja | Registeradresse, dezimal oder hex | `100`, `0x64` |
| `name` | nein | Bezeichnung | `Leistung L1` |
| `slave_id` | nein | Geräteadresse | `1` |
| `typ` | nein | Registertyp | `holding`, `input`, `coil`, `discrete` (auch `hr`, `ir`, `fc3`, `fc4`) |
| `datentyp` | nein | Datentyp | `uint16`, `int16`, `uint32`, `int32`, `float32`, `uint64`, `int64`, `float64`, `string` (auch `u16`, `s32`, `float` ...) |
| `anzahl` | nein | Anzahl Register bei `string` | `8` |
| `faktor` | nein | Skalierung, Wert = Rohwert × Faktor | `0.1` |
| `offset` | nein | wird nach dem Faktor addiert | `-100` |
| `einheit` | nein | Einheit für Home Assistant | `°C`, `W` |
| `wortfolge` | nein | Reihenfolge bei 32/64 Bit | `big` (AB CD), `little` (CD AB) |
| `schreibwert` | nein | Wert zum Schreiben | `21.5`, `1` |

Fehlende Werte kommen aus den Vorgaben in der Oberfläche. Deutsche Spaltennamen
wie `Bezeichnung`, `Register` oder `Faktor` werden auch erkannt.

Der Test **liest standardmäßig nur**. Schreibwerte werden nur gesendet, wenn
*Schreibwerte wirklich senden* angehakt ist.

Pro Zeile siehst du:

- **OK**: Gerät hat geantwortet, mit Wert und Rohwert.
- **Timeout**: keine Antwort. Meist falsche Slave-ID, Baudrate/Parität oder Verkabelung (A/B vertauscht).
- **Modbus-Fehler**: Gerät hat geantwortet, aber abgelehnt, z.B. *Illegal Data Address (02)* = diese Adresse gibt es nicht.

### Werte aus der Liste schreiben

Nach dem Laden zeigt die Tabelle jedes Register als Zeile. Bei beschreibbaren
Registern (holding, coil) gibt es ein Feld **Neuer Wert** mit den Knöpfen
**Senden** und **Lesen**. Wert eintippen und *Senden* klicken (oder Enter
drücken). Danach wird zurückgelesen und unter *Aktueller Wert* angezeigt. Ist in
der Datei ein `schreibwert` eingetragen, steht er schon vorausgefüllt im Feld.
Mit *nur beschreibbare* blendest du die reinen Leseregister aus.

*Nur Fehler wiederholen* testet nur die fehlgeschlagenen Zeilen noch einmal.
*Ergebnis als CSV* exportiert alles mit `;` als Trennzeichen und Dezimalkomma,
so dass es direkt in ein deutsches Excel passt.

## In Home Assistant übernehmen

Unter der Tabelle gibt es den Bereich **In Home Assistant übernehmen**. In der
Spalte **HA** sind nach dem Test alle Register mit *OK* angehakt, du kannst
Haken setzen oder entfernen. *Vorschau* zeigt das fertige YAML, *In HA schreiben*
(zweimal klicken) speichert es als `/config/packages/modbus_tester.yaml`. Eine
schon vorhandene Datei wird vorher als `.bak` gesichert. Eine fremde Datei mit
gleichem Namen wird nicht überschrieben.

- Input- und Holding-Register werden **Sensoren**, Coils und Discrete Inputs
  werden **Binärsensoren**. Port, Baudrate, Parität usw. kommen aus der
  aktuellen Verbindung, die Adressbasis wird eingerechnet.
- Holding-Register sind in HA nur lesbar. Schreiben geht in HA über die Aktion
  `modbus.write_register` mit `hub: modbus_tester`.

Damit Home Assistant die Datei lädt:

1. **Einmalig** Packages in `configuration.yaml` aktivieren (das Tool zeigt an, ob das schon so ist):
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
2. Konfiguration prüfen (Einstellungen › System › Neu starten › *Konfiguration prüfen*).
3. Im Tester *Trennen* und das Add-on stoppen.
4. Home Assistant neu starten.

**Achtung Port-Belegung:** Danach nutzt die Modbus-Integration von Home Assistant
den Adapter dauerhaft. Der Tester kann dann nicht gleichzeitig darauf zugreifen.
Zum erneuten Testen die Datei z.B. in `modbus_tester.yaml.off` umbenennen und HA
neu starten.

## Hinweise

- Ein serieller Port kann nur von einem Programm gleichzeitig genutzt werden.
  Wenn die Modbus-Integration von Home Assistant denselben Adapter nutzt, muss sie
  während des Tests deaktiviert sein.
- Das Add-on startet nicht automatisch mit Home Assistant (`boot: manual`), damit
  es den Port nicht dauerhaft belegt. Nach dem Testen einfach stoppen.
