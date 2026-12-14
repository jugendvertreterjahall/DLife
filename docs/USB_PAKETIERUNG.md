# DLife auf dem USB-Stick – Installation und Paketierung (Stand 13.12.2026)

## Kurzfassung

- **Fertig vorbereitet und geprüft: tragbares Windows-Paket.** `packaging/usb_bauen.py` baut den Ordner `DLife/` – direkt auf einen Stick oder in einen beliebigen Ordner. Es wird nichts installiert und nichts heruntergeladen.
- **Geprüft:** Mit seiner *eigenen* Python-Laufzeit und seinem *eigenen* Programmordner besteht das Paket die komplette Offline-Prüfung (20/20: Start, alle Bereiche, Kernfunktionen, Backup und Wiederherstellen, verständliches Scheitern netzabhängiger Funktionen; ohne Internet, ohne KI-Dienst). `sys.path` des Pakets enthält nur eigene Pfade.
- **Noch nicht geprüft:** Doppelklick auf `DLife starten.bat` (öffnet ein echtes Fenster – bitte einmal von Hand), ein echter Stick (Geschwindigkeit), ein zweiter Windows-PC.
- **Offene Entscheidungen bei dir:** bootfähiger Stick ja/nein (siehe unten), Lizenz für den Verkauf, ggf. weitere Betriebssysteme.

## Aufbau des Pakets

```
DLife/
  DLife starten.bat                       Start ohne Konsolenfenster (pythonw)
  DLife starten (mit Fehlerausgabe).bat   Start mit Konsole – zeigt Fehler
  LIESMICH.txt                            Kurzanleitung für Nutzer
  LIZENZEN/                               Python, Tcl/Tk, Drittanbieter-Liste (Paketlizenzen liegen in python/Lib/site-packages/*.dist-info)
  python/                                 Python 3.14 (Interpreter, DLLs, Standardbibliothek ohne Tests, Tcl/Tk) + genau die Pakete aus requirements-lock.txt
  programm/                               nur von Git verfolgte Programmdateien (ohne Tests und Entwicklerdoku)
  Daten/                                  alle Nutzerdaten (der Starter setzt DLIVE_BASE_DIR hierher)
  .dlife_paket                            Kennung: Bauzeit, Programmstand, Python-Version, Pakete
```

Größe beim Probebau: **72,3 MiB** (Laufzeit 38,6 · Pakete 28,9 · Programm 4,8 MiB, 176 Dateien). Bauzeit ≈ 30–40 s.

## Bauen

```
.venv\Scripts\python.exe packaging\usb_bauen.py E:\
```

- Muss mit der Projekt-`.venv` laufen (genau die getesteten Paketfassungen; abweichende Fassungen → Abbruch).
- **Sicherheit:** Ins Paket kommen nur Dateien, die Git verfolgt – `Daten/`, `.env` (Mail-Zugang), Caches und die `.venv` können nicht hinein; zusätzlich wird das fertige Paket auf `.env` geprüft. Optionale Pakete (u. a. die GPL-lizenzierten Teile von `pyautogui`) kommen nicht mit.
- **Neubau/Update:** Liegt am Ziel schon ein DLife-Paket (Kennung `.dlife_paket`), werden nur `python/` und `programm/` ersetzt – **`Daten/` bleibt unberührt**. Ein fremder, nicht leerer Ordner wird nie überschrieben; das Ziel darf nicht im Projektordner liegen.

## Prüfen

- `tests/test_usb_paket.py`: Dateiauswahl (keine Daten/Geheimnisse/Entwicklung), fremde Ziele, Neubau behält Daten; langsamer Test baut ein ganzes Paket in einen Testordner und importiert alle Pflicht-Pakete mit dessen eigener Laufzeit.
- Vollprobe wie am 12.12.: das Paket bauen, dann `tests/offline_treiber.py` mit `python/python.exe` des Pakets starten, `DLIVE_PRUEF_PROGRAMM=<Paket>\programm` und `DLIVE_BASE_DIR=<Paket>\Daten` setzen (`PYTHONNOUSERSITE=1`, kein `PYTHONPATH`).

## Hinweise für den Betrieb vom Stick

- **Dateisystem exFAT oder NTFS.** FAT32 kann keine Dateien über 4 GiB – große Videos und Backups mit Videos passen dann nicht (DLife prüft vorher den freien Platz, nicht aber das Dateisystem).
- Backups zusätzlich an einem zweiten Ort aufbewahren – ein Stick kann verloren gehen oder kaputtgehen.
- Start auf diesem Rechner (SSD) ≈ 12–15 s bis das Fenster steht; von einem langsamen Stick (USB 2.0) wird es länger dauern – **auf echter Hardware noch nicht gemessen.**
- Virenscanner können ein unsigniertes `pythonw.exe` von einem Wechseldatenträger beim ersten Start prüfen oder nachfragen. Für den Verkauf wäre eine Code-Signatur zu klären.

## Bootfähiger Stick (Ziel aus E30) – noch zu entscheiden

Das tragbare Windows-Paket läuft auf vorhandenem Windows. Ein **bootfähiger** Stick (eigenes Betriebssystem, z. B. ein Linux-Live-System mit DLife und dauerhaftem Speicher) ist ein eigenes Projekt:

| | Tragbares Windows-Paket (fertig) | Bootfähiger Linux-Stick |
|---|---|---|
| Läuft auf | Windows 10/11 x64 | fast jedem PC (Start vom Stick), unabhängig vom installierten System |
| Aufwand | erledigt | hoch: Linux-Basis wählen, DLife unter Linux prüfen (Pfade, Tk, Schriften), Persistenz, Bootloader, Updates |
| Downloads | keine | Linux-Abbild und Werkzeuge (**nur mit deiner Freigabe**) |
| Lizenzen | Python (PSF), Tcl/Tk, Pakete (siehe Liste) | zusätzlich GPL-Komponenten des Systems – Quellcode-Bereitstellung nötig |

Empfehlung: zuerst das Windows-Paket auf einem echten Stick ausprobieren; danach entscheiden, ob der bootfähige Weg für den Verkauf nötig ist.

## Vor einem Verkauf offen

- Lizenzentscheidung für DLife selbst (F5: bisher nur erfasst) und Lizenzhinweise im Paket vervollständigen.
- Tests auf einem zweiten PC und echtem Stick; Code-Signatur; ggf. macOS/Linux.
