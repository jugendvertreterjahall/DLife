<p align="center">
  <img src="Assets/DLife_Symbol.png" alt="DLife" width="112">
</p>

<h1 align="center">DLife</h1>

<p align="center">
  <b>Dein digitales Leben an einem Ort – lokal, privat und mit eigenem KI-Assistenten.</b><br>
  Aufgaben, Notizen, Kalender, Lernpläne, Schulnoten, Fitness, Passwörter und Jarvis in einer Windows-App.
  Deine Daten bleiben auf deinem Rechner.
</p>

<p align="center">
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6">
  <img alt="Version 0.9.1 Beta" src="https://img.shields.io/badge/Version-0.9.1%20Beta-ffd54a">
  <img alt="Python 3.14" src="https://img.shields.io/badge/Python-3.14-3776AB">
  <img alt="Tests" src="https://img.shields.io/badge/Tests-1270%2B%20automatisiert-2ea44f">
  <img alt="Lizenz" src="https://img.shields.io/badge/Lizenz-alle%20Rechte%20vorbehalten-lightgrey">
</p>

<p align="center">
  <a href="https://github.com/jugendvertreterjahall/DLife/raw/main/download/DLife-Setup-0.9.1.exe"><b>⬇ DLife für Windows herunterladen</b></a>
  &nbsp;·&nbsp; <a href="https://github.com/jugendvertreterjahall/DLife/raw/main/download/DLife-Portable-0.9.1.zip">Tragbare Version (USB)</a>
  &nbsp;·&nbsp; <a href="#in-5-minuten-startklar">Schnellstart</a>
  &nbsp;·&nbsp; <a href="#alles-nutzen--was-du-dafür-brauchst">Alles nutzen</a>
  &nbsp;·&nbsp; <a href="#english">English</a>
</p>

![DLife – Startseite „Heute“ im Demo-Modus](docs/screenshots/01_heute.png)

## Was ist DLife?

DLife bündelt, was im Alltag sonst auf viele Apps verteilt ist: Die Startseite **„Heute“** zeigt Termine, Aufgaben,
Lernfortschritt, Noten und Trainings auf einen Blick. Dahinter stehen vollwertige Bereiche für Organisation, Lernen,
Schule, Fitness und Sicherheit – und **Jarvis**, ein KI-Assistent, der lokal auf deinem Rechner läuft und Aufträge in
natürlicher Sprache erledigt („Lege für morgen 17 Uhr Fußballtraining an“).

Grundsatz: **local first.** Es gibt kein Konto beim Anbieter, keine Werbung und keine Übertragung von Nutzungsdaten.
Verbindungen zu fremden Diensten (Schulportal, Mail, KI-Modelle) entstehen nur, wenn du sie selbst einrichtest.

## Highlights

| Bereich | Was DLife kann |
|---|---|
| **Heute** | Tagesübersicht mit Terminen, Aufgaben, „Als Nächstes“, Lernfortschritt, Notenschnitt und Trainings |
| **Organisation** | Aufgaben mit Ordnern, Fälligkeit und Erinnerungen, Notizen mit Suche und Archiv, Kalender, Desktop-Widgets |
| **Lernen** | Lernpläne mit Modulen und Schritten, Import aus Dokumenten und Video-Links, Fortschritt je Plan |
| **Schule** | Notenverlauf je Fach und gesamt, Fächervergleich ohne Fächergrenze, Schulziele, Schuljahresvergleich; optional automatischer Abruf über beste.schule |
| **Fitness** | Trainingspläne, Übungsbibliothek, Workouts, Fortschritt, Rekorde, Ziele und Erfolge |
| **Jarvis (KI)** | Lokale Modelle über Ollama, Aufträge in natürlicher Sprache, Chats als Notiz, ToDo oder Lernplan übernehmen, Notizen zusammenfassen, Bestätigung vor kritischen Aktionen |
| **Kommunikation** | Postfach (IMAP/SMTP) mit Suche, Anhängen und Mail-Aufträgen an Jarvis |
| **Sicherheit** | Passwort-Tresor (AES-256-GCM), optionale Konten mit Passwort, Rechte für Besitzer und Mitverwaltung, Backups |
| **Für Einsteiger** | Geführter Erststart, kurze Einrichtungsprüfung, Demo-Modus mit erfundenen Daten, Hilfe & Support in der App |

## In 5 Minuten startklar

1. **[DLife-Setup-0.9.1.exe herunterladen](https://github.com/jugendvertreterjahall/DLife/raw/main/download/DLife-Setup-0.9.1.exe)**
   (≈ 30 MB, Windows 10/11, 64 Bit). Prüfsumme: [`download/DLife-Setup-0.9.1.exe.sha256`](download/DLife-Setup-0.9.1.exe.sha256).
2. **Doppelklick auf die Datei.** Weil DLife noch nicht digital signiert ist, warnen Browser und Windows beim ersten Mal:
   im Browser ggf. **„Beibehalten“**, bei Windows SmartScreen **„Weitere Informationen“ → „Trotzdem ausführen“.**
3. **Assistent durchklicken** – keine Administratorrechte, keine Downloads, kein Autostart. Startmenü- und
   Desktop-Verknüpfung werden angelegt.
4. **Erster Start:** Nutzungsbedingungen und Datenschutzhinweise bestätigen, danach zeigt eine kurze Prüfung, was du
   optional einrichten kannst. Alles Weitere findest du jederzeit oben rechts unter **Einstellungen → Einrichtung** bzw.
   **→ Hilfe & Support**.
5. **Neugierig?** Unter **Einstellungen → Hilfe & Support → Demo ansehen** öffnet sich DLife mit erfundenen
   Beispieldaten – getrennt von deinen echten Daten.

Entfernen geht jederzeit über **Windows-Einstellungen → Apps → DLife**. Deine Daten bleiben dabei erhalten, außer du
wählst ausdrücklich „Auch meine Daten löschen“.

### Ohne Installation: tragbare Version für den USB-Stick

1. **[DLife-Portable-0.9.1.zip herunterladen](https://github.com/jugendvertreterjahall/DLife/raw/main/download/DLife-Portable-0.9.1.zip)**
   (≈ 28 MB, Prüfsumme: [`download/DLife-Portable-0.9.1.zip.sha256`](download/DLife-Portable-0.9.1.zip.sha256)).
2. **Entpacken**, z. B. direkt auf einen USB-Stick (≈ 75 MB Platz, am besten exFAT oder NTFS).
3. Im Ordner `DLife` **Doppelklick auf `DLife.exe`**. Es wird nichts installiert; SmartScreen fragt wie oben.

Alles, was du anlegst, liegt im Ordner `DLife\Daten` neben dem Programm – du nimmst DLife samt Daten auf dem Stick
mit. Für ein Update `python`, `programm` und `DLife.exe` durch die neue Fassung ersetzen; `Daten` bleibt, wie er ist.

## Alles nutzen – was du dafür brauchst

Die meisten Bereiche funktionieren **sofort und offline**. Für drei Erweiterungen brauchst du einen eigenen Zugang:

| Bereich | Sofort nutzbar | Für die volle Nutzung |
|---|---|---|
| Heute, Aufgaben, Notizen, Kalender, Lernpläne, Hobbys, Fitness, Passwörter, Backups | ✅ | nichts weiter |
| Notenverlauf und Schulziele | ✅ Noten selbst eintragen | **beste.schule:** auf beste.schule einen persönlichen Zugangsschlüssel (Token) erzeugen, in DLife unter *Einrichtung → Schule einrichten* einfügen – Noten und Stundenplan kommen dann automatisch |
| Jarvis (KI-Assistent) | feste Aufträge wie „Lege ein ToDo … an“ | **Ollama** (kostenlos, [ollama.com](https://ollama.com)) installieren, dann in DLife *Einrichtung → KI einrichten*: DLife erkennt deinen Rechner und empfiehlt ein passendes Modell (Größe, Speicherbedarf und Lizenz werden vor dem Download angezeigt) |
| Postfach und Mail-Aufträge | – | Mail-Adresse, Passwort und IMAP-Server unter *Einrichtung → Mail einrichten*; bei Gmail, GMX, web.de u. a. ein **App-Passwort** verwenden |
| Outlook und Teams | – | experimentell: eigene Microsoft-App-Registrierung (Client-ID) nötig |
| Mehrere Personen am selben PC | ✅ ohne Konto | *Konto → Mit Passwort schützen …* legt ein Besitzerkonto an; weitere Konten verwaltet der Besitzer |

Welches Modell passt? „KI einrichten“ ordnet deinen Rechner einer von vier Hardwareklassen zu – von „wenig
Arbeitsspeicher, keine eigene Grafikkarte“ bis „eigene Grafikkarte“ – und empfiehlt passende Modelle.

## Screenshots

| | |
|---|---|
| ![Notenverlauf – Fächervergleich](docs/screenshots/02_noten.png) | ![Fitness](docs/screenshots/03_fitness.png) |
| **Schule:** Fächervergleich aller Fächer | **Fitness:** Start mit Fortschritt und Schnellaktionen |
| ![Einrichtung](docs/screenshots/05_einrichtung.png) | ![Fitness – Fortschritt](docs/screenshots/04_fortschritt.png) |
| **Einrichtung:** Status von KI, Schule und Mail | **Fortschritt:** Diagramme im gewählten Farbschema |
| ![Rechtstexte beim ersten Start](docs/screenshots/06_rechtstexte.png) | ![Kurze Einrichtungsprüfung](docs/screenshots/07_kurze_pruefung.png) |
| **Erster Start:** Nutzungsbedingungen und Datenschutz | **Kurze Prüfung:** nur das, was noch fehlt |

Alle Screenshots zeigen den Demo-Modus mit erfundenen Daten.

## Datenschutz und Sicherheit

- Alle Inhalte liegen lokal: installiert in `%LOCALAPPDATA%\DLife`, in der tragbaren Fassung auf dem USB-Stick.
- Zugangsdaten (Schule, Mail, KI-Schlüssel) sind mit dem Windows-Datenschutz (DPAPI) an Rechner und Windows-Konto
  gebunden; der Passwort-Tresor ist mit deinem Hauptpasswort verschlüsselt (Argon2id bzw. scrypt, AES-256-GCM).
- Protokolle filtern Zugangsdaten heraus. Externe Verbindungen entstehen nur nach deiner Einrichtung, Aktionen mit
  Wirkung nach außen führt Jarvis nur nach deiner Bestätigung aus.
- Details: [Datenschutzhinweise](rechtliches/datenschutz.md) und [Nutzungsbedingungen](rechtliches/nutzungsbedingungen.md)
  (Entwürfe, rechtlich zu prüfen).

## Technik

- **Python 3.14** mit **CustomTkinter** (Oberfläche), **SQLite** (Daten), `cryptography` (Tresor), `requests`
- **Lokale KI** über die Ollama-Schnittstelle; Modellkatalog mit Rechnerprofil (RAM, Grafikkarte, freier Speicher)
- **Windows-Starter und Installer** in C# (.NET Framework 4, Teil von Windows): `DLife.exe` startet ohne
  Konsolenfenster, `DLife-Setup.exe` installiert pro Benutzer, getrennt nach Programm, Daten und Sicherungen
- **Tragbares Paket** mit eigener Python-Laufzeit für den USB-Stick
- **Qualität:** über 1.270 automatisierte Tests (Logik, Oberfläche, Farbschema und Kontrast, Offline-Betrieb,
  Installation und Erststart), Linting mit Ruff

<details>
<summary><b>Selbst bauen und testen (für Entwickler)</b></summary>

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt -r requirements-dev.txt
.venv\Scripts\python.exe launcher.py
```

```powershell
.venv\Scripts\python.exe -m pytest -q
```

```powershell
.venv\Scripts\python.exe packaging\installer_bauen.py C:\Ausgabe
```

Der letzte Befehl baut `DLife-Setup-<Version>.exe` mit eigener Python-Laufzeit; Details stehen in
[`docs/entwicklung/INSTALLATION.md`](docs/entwicklung/INSTALLATION.md).
</details>

## Status

DLife ist eine **Beta (0.9.1)**: im Alltag nutzbar und breit getestet, aber noch in Entwicklung. Bekannt und geplant:

- digitale Signatur der Windows-Programme (dann entfällt die SmartScreen-Warnung),
- geprüfte Rechtstexte und Anbieterangaben vor einem kommerziellen Einsatz,
- Feinschliff einzelner Ansichten und eine Linux-Basis.

## Support

Fragen, Probleme oder Ideen? Bitte über die **[Issues](https://github.com/jugendvertreterjahall/DLife/issues)** melden –
in DLife findest du den Link unter *Einstellungen → Hilfe & Support*. Beiträge dort sind öffentlich; bitte keine
Passwörter oder privaten Daten posten.

## Lizenz

© 2026 NiklasK. – **Alle Rechte vorbehalten.** Der Quellcode ist öffentlich einsehbar; Ansehen, Forken auf GitHub und
das Ausprobieren für eigene, nicht-kommerzielle Zwecke sind erlaubt. Weitergabe, Verkauf, kommerzielle Nutzung und
veränderte Fassungen nur mit schriftlicher Erlaubnis – siehe [LICENSE](LICENSE). Bestandteile anderer Rechteinhaber
stehen unter ihren eigenen Lizenzen ([Übersicht](docs/DRITTANBIETER_LIZENZEN.md)).

---

## English

**DLife** is a local-first personal life manager for Windows: tasks, notes, calendar, learning plans, school grades,
fitness, a password vault and **Jarvis**, an AI assistant that runs on your own machine via Ollama. No vendor account,
no ads, no telemetry – your data stays on your computer.

- **Download:** [DLife-Setup-0.9.1.exe](https://github.com/jugendvertreterjahall/DLife/raw/main/download/DLife-Setup-0.9.1.exe)
  (Windows 10/11, 64-bit) or the portable
  [DLife-Portable-0.9.1.zip](https://github.com/jugendvertreterjahall/DLife/raw/main/download/DLife-Portable-0.9.1.zip) –
  unzip it, e.g. onto a USB stick, and run `DLife.exe`; all data stays in the `Daten` folder next to it. The programs
  are not yet code-signed: keep the download if your browser asks, then choose *More info → Run anyway* in the
  SmartScreen dialog. No admin rights, no downloads, no autostart.
- **First steps:** accept the (German) terms, then a short check shows what you can optionally set up. Try the
  **demo mode** with fictional data via *Einstellungen → Hilfe & Support → Demo ansehen*.
- **Full use:** install [Ollama](https://ollama.com) and pick a model in *Einrichtung → KI einrichten*; add a
  beste.schule token for automatic grades; add IMAP/SMTP credentials (app password) for the mailbox.
- **Tech:** Python 3.14, CustomTkinter, SQLite, Ollama, C# launcher and installer; 1,270+ automated tests.
- **Status:** beta 0.9.1, UI in German. **License:** all rights reserved – viewing, forking on GitHub and personal,
  non-commercial use are permitted; see [LICENSE](LICENSE). Questions: [Issues](https://github.com/jugendvertreterjahall/DLife/issues).
