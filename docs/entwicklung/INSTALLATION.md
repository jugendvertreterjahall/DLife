# DLife unter Windows installieren, aktualisieren, entfernen (E41)

## Für Nutzer

* **Installieren:** `DLife-Setup-<Version>.exe` doppelklicken → Assistent (Willkommen → Was passiert → Ordner und
  Verknüpfungen → Installation → Fertig). Keine Administratorrechte, keine Downloads, kein Autostart.
* **Starten:** Startmenü oder Desktop „DLife“ (Symbol mit dem DLife-„D“). Zur Fehlersuche gibt es im Startmenü
  „DLife (mit Fehlerausgabe)“.
* **Aktualisieren:** neues Setup ausführen. Ersetzt werden nur `python` und `programm`; Daten und Sicherungen bleiben.
* **Entfernen:** Windows-Einstellungen → Apps → DLife, oder Startmenü „DLife deinstallieren“. Daten und Sicherungen
  bleiben erhalten, außer man wählt ausdrücklich „Auch meine Daten löschen“ (zweite Rückfrage). Sicherungen bleiben immer.
* **Vom USB-Stick umziehen:** Im Assistenten „Daten vom Stick übernehmen …“ und den Ordner `DLife` auf dem Stick wählen.
  Vorher legt DLife eine geprüfte ZIP-Sicherung an. Das geht nur in einen leeren Datenordner, der Stick bleibt unverändert.
* **SmartScreen:** Die Programme sind nicht digital signiert. Windows kann beim ersten Start „Der Computer wurde durch
  Windows geschützt“ zeigen → „Weitere Informationen“ → „Trotzdem ausführen“. Eine Codesignatur (Zertifikat, kostenpflichtig)
  ist eine Entscheidung des Anbieters.

## Ordner

| Was | Installiert | Tragbar (USB) |
|---|---|---|
| Programm | `%LOCALAPPDATA%\Programs\DLife` (`DLife.exe`, `python`, `programm`) | `<Stick>\DLife` |
| Daten | `%LOCALAPPDATA%\DLife\Daten` | `<Stick>\DLife\Daten` |
| Sicherungen | `%LOCALAPPDATA%\DLife\Sicherungen` | `<Stick>\DLife\Daten\Backups` |
| Demo | `%LOCALAPPDATA%\DLife\Demo` | `<Stick>\DLife\Demo` |

Welche Fassung läuft, erkennt `src/core/paths.py` an der Markierung neben `programm`: `dlife_installation.json`
(installiert) bzw. `.dlife_paket` (tragbar). `DLIVE_BASE_DIR` hat Vorrang (Tests, Starter).

## Bauen (Entwickler)

```powershell
.venv\Scripts\python.exe packaging\symbol_erzeugen.py
```

```powershell
.venv\Scripts\python.exe packaging\installer_bauen.py C:\Pfad\außerhalb\des\Projekts
```

* Ergebnis: `DLife-Setup-<Version>.exe` (≈ 30 MB) + `.sha256` + `bau_bericht.json`. Mit `--paket-behalten` liegt die
  tragbare Fassung (mit `DLife.exe`) zusätzlich als `DLife-tragbar` daneben.
* Werkzeuge: Projekt-`.venv` und der C#-Compiler von .NET Framework 4 (`csc.exe`, Teil von Windows) – nichts wird
  heruntergeladen. Quellen der beiden Programme: `packaging/windows/DLife.cs`, `packaging/windows/Setup.cs`.
* Das Einführungsvideo (`Assets/Einfuehrung/*.mp4`) ist von Git ausgenommen, wird aber mitgepackt.

## Prüfläufe ohne Eingriff ins System

* `DLIFE_SETUP_TEST_ZIEL=<Ordner>`: Der Assistent installiert alles in diesen Ordner (auch Startmenü und Desktop) und
  schreibt **nicht** in die Registry, sondern `registry.json`.
* `DLIFE_SETUP_AUTOMATISCH=1`: klickt sich ohne Rückfragen durch (DLife wird nicht gestartet).
* `DLIFE_DEINSTALL_AUTOMATISCH=1`: Deinstallation ohne Rückfragen (Daten bleiben immer).

Am 13.12.2026 so geprüft: echte `DLife-Setup.exe` → Installation (3015 Dateien, 4 Verknüpfungen mit DLife-Symbol) →
installierte `DLife.exe` gestartet (Titel „DLife“, Daten im getrennten Ordner) → Deinstallation (Programmordner,
Verknüpfungen und Eintrag entfernt, Daten und Sicherungen erhalten). **Nicht geprüft:** echte Installation in dein
Benutzerprofil mit Startmenü/Desktop/„Apps“, Windows SmartScreen, ein zweiter PC.
