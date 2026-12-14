# Einführungsvideo für DLife – Fahrplan, Aufnahme, Einbau

Du nimmst das Video selbst auf. Dieses Dokument hilft dir, es so professionell und übersichtlich wie möglich zu machen,
und beschreibt, wie es in DLife erscheint.

## Wie DLife das Video zeigt

* **Nur ganz neue Nutzer, nur beim allerersten Start und vor allem anderen:** Es öffnet sich das Willkommensfenster
  „Willkommen bei DLife“ mit Vorschaubild, Dauer und Kapiteln, und das Video startet sofort im Videoplayer von Windows.
  Der Player bietet Vollbild, Spulen und Untertitel. „Weiter zu DLife“ führt danach zur Bestätigung der
  Nutzungsbedingungen und zu einer kurzen Prüfung, die nur zeigt, was noch nicht eingerichtet ist.
* **Bestehende Konten sehen das Video nie automatisch** (so wie sie auch nie eingerichtet werden).
* **Jederzeit erneut:** Einstellungen → Hilfe & Support → „Einführungsvideo ansehen“.
* **Fehlt die Videodatei, gibt es keine Einführung.** Nutzer sehen dann auch keinen Platzhalter.

## 1. Aufbau (Vorschlag, 3–4 Minuten)

Kurz hält die Aufmerksamkeit. Jede Szene zeigt **eine** Sache und endet mit einem sichtbaren Ergebnis.

| Zeit | Szene | Bild / Aktion am Bildschirm | Gesprochen (Vorschlag) | Übergang |
|---|---|---|---|---|
| 0:00–0:15 | **Das Problem** | Schnelle Schnitte: Zettel, verschiedene Apps, Browser-Tabs | „Aufgaben hier, Noten dort, Lernvideos irgendwo – und am Ende weißt du nicht mehr, was heute wichtig ist.“ | Schnitt auf Schwarz |
| 0:15–0:30 | **Die Lösung** | Logo-Animation von DLife, Klick auf START | „DLife bringt deinen Alltag an einen Ort – auf deinem eigenen Rechner.“ | Logo zoomt in die App |
| 0:30–0:55 | **Heute** | Startseite „Heute“: Aufgaben, Termine, Lernstand | „Jeden Tag siehst du hier auf einen Blick, was ansteht.“ | Klick in der Seitenleiste |
| 0:55–1:20 | **Aufgaben & Kalender** | Aufgabe anlegen, erscheint auf „Heute“; Termin im Kalender | „Eine Aufgabe ist in Sekunden angelegt – mit Datum und Erinnerung.“ | Seitenleiste |
| 1:20–1:55 | **Schule** | Notenverlauf, „Fächervergleich“ (alle Fächer auf einer Skala), Schulziel | „Deine Noten – automatisch von beste.schule oder selbst eingetragen. Du siehst sofort, wo du stehst.“ | Seitenleiste |
| 1:55–2:15 | **Lernen** | Lernplaner mit Modulen, Schritten, Offline-Video | „Lernpläne mit Schritten und Videos – auch offline.“ | Seitenleiste |
| 2:15–2:45 | **Jarvis (KI)** | Frage stellen; Auftrag „Lege ein ToDo …“; Ergebnis erscheint | „Jarvis ist dein Assistent – er beantwortet Fragen und erledigt Aufträge. Lokal auf deinem Rechner.“ | Seitenleiste |
| 2:45–3:05 | **Fitness & Design** | Training, Fortschrittsdiagramm; Farbschema wechseln | „Training, Fortschritt, Ziele – und DLife sieht so aus, wie du willst.“ | Weiche Blende |
| 3:05–3:25 | **Sicher & einfach** | Einstellungen → Einrichtung; Backup-Knopf | „Alles bleibt bei dir. KI, Schule und Mail sind optional – unter Einstellungen → Einrichtung.“ | Weiche Blende |
| 3:25–3:40 | **Los geht's** | Startseite, Logo | „Viel Spaß mit DLife! Fragen? Einstellungen → Hilfe & Support.“ | Abblende |

## 2. Aufnahme vorbereiten

1. **Demo-Modus verwenden:** Einstellungen → Hilfe & Support → „Demo ansehen“. Die Demo zeigt erfundene Beispieldaten
   (Aufgaben, Termine, 10 Fächer mit Noten, Lernplan, Trainings) und ist von deinen echten Daten getrennt.
   **Vor jedem neuen Versuch „Demo zurücksetzen“** – so ist der Ausgangszustand immer gleich.
   Hinweis: Die Demo trägt oben das gelbe Band „DEMO-MODUS“. Das ist ehrlich und für ein Einführungsvideo in Ordnung.
   Ohne Band müsstest du in einem frischen Datenordner mit eigenen, erfundenen Einträgen aufnehmen.
2. **Bildschirm:** 1920×1080, Windows-Skalierung 100 % oder 125 %, DLife maximiert.
   Benachrichtigungen aus (Windows: „Nicht stören“), Desktop und Taskleiste aufgeräumt, keine privaten Fenster offen.
3. **Ablauf proben:** Szenen einmal ohne Aufnahme durchklicken. Zeige keine echten Namen, Mails oder Noten.

## 3. Aufnahme mit OBS Studio (auf deinem PC installiert)

* Einstellungen → Video: Basis- und Ausgabeauflösung **1920×1080**, **30 FPS** (für Bildschirminhalte völlig ausreichend).
* Einstellungen → Ausgabe → Aufnahme: Format **MKV** (übersteht Abstürze), danach Datei → „Aufnahmen remuxen“ → MP4.
  Encoder **NVIDIA NVENC H.264** (deine RTX 3070), Qualitätssteuerung **CQP 18–20**.
* Audio: **48 kHz**. Mikrofonfilter: „Rauschunterdrückung“ und „Kompressor“.
* Quelle: „Fensteraufnahme“ des DLife-Fensters. Für den Logo-Einstieg kurz „Bildschirmaufnahme“.

## 4. Ton

* Headset oder Mikrofon nah am Mund, ruhiger Raum, langsam und freundlich sprechen.
* Optional Sprache getrennt mit **Audacity** aufnehmen: Rauschverminderung, dann „Lautheit normalisieren“ auf
  **−16 LUFS**.
* Hintergrundmusik nur lizenzfrei und leise (etwa −25 dB unter der Stimme).

## 5. Schnitt (MAGIX Video deluxe oder Movavi)

* Pausen und Versprecher herausschneiden; Zoom auf wichtige Stellen (z. B. den Fächervergleich).
* Kapiteltitel als Bauchbinde in den Farben des Logos: Gelb `#ffd54a` auf Dunkelblau `#070e15`, Schrift Candara.
* Gleiche Übergänge im ganzen Video (harte Schnitte oder kurze Blenden, nicht gemischt).

## 6. Export

* **MP4, H.264 (High Profile), 1920×1080, 30 FPS, Bitrate 5–6 Mbit/s (VBR), AAC 160 kbit/s, „Fast Start“ an.**
* Ziel: **unter 150 MB** – das Video wird Teil des Installationspakets.
* Untertitel als **SRT** (deutsch) mit genau dem Namen des Videos: `DLife_Einfuehrung.srt`. Der Windows-Player lädt
  sie dann automatisch. Untertitel helfen allen, die ohne Ton schauen.
* Vorschaubild **1280×720 PNG** (Logo + „Willkommen bei DLife“ + Dauer) als `DLife_Einfuehrung_Vorschau.png`.

## 7. Einbauen

1. Dateien nach `Assets/Einfuehrung/` legen: `DLife_Einfuehrung.mp4`, optional `DLife_Einfuehrung.srt` und
   `DLife_Einfuehrung_Vorschau.png`.
2. In `Assets/Einfuehrung/einfuehrung.json` eintragen: `"dauer": "3:40"` und die Kapitel, z. B.
   `"kapitel": [{"zeit": "0:00", "titel": "Was ist DLife?"}, {"zeit": "0:30", "titel": "Heute"}, …]`.
3. Installer neu bauen: `.venv\Scripts\python.exe packaging\installer_bauen.py <Ausgabeordner>`. Das Video kommt mit,
   bleibt aber außerhalb von Git (große Datei, siehe `.gitignore`).

## 8. Erststart wie ein neuer Nutzer testen

So siehst du den ersten Start genau wie jemand, der DLife zum ersten Mal öffnet, mit einem leeren Wegwerf-Datenordner.
Deine echten Daten werden dabei nicht berührt.

```powershell
$env:DLIVE_BASE_DIR="$env:TEMP\DLife-Erststart-Test"; $env:DLIVE_DATA_DIR=$env:DLIVE_BASE_DIR; & ".venv\Scripts\pythonw.exe" "DLive bis zum Ende.py"
```

Danach den Ordner `%TEMP%\DLife-Erststart-Test` löschen.

## 9. Checkliste vor der Veröffentlichung

- [ ] Ton gleichmäßig laut, keine Störgeräusche
- [ ] Keine echten Namen, Mails, Noten oder Zugangsdaten im Bild
- [ ] Untertitel geprüft (Rechtschreibung, Zeitpunkte)
- [ ] Kapitelzeiten in `einfuehrung.json` stimmen mit dem Video überein
- [ ] Video unter 150 MB, startet im Windows-Player, Vollbild geht
- [ ] Erststart-Test (Abschnitt 8) einmal durchgeklickt
