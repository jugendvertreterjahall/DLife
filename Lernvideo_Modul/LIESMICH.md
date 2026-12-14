# YouTube-Lernplan-Import für DLive – Setup

## 1. Dateien einfügen

```
Eigentlicher Gesamter Code/
├── Lernvideo_Modul/              ← komplett NEU, hierhin kopieren (Ordner-Ebene wie Cards/, KI_Module/)
│   ├── __init__.py
│   ├── youtube_parser.py
│   ├── youtube_metadata.py
│   ├── dokument_import.py
│   ├── video_store.py
│   └── import_vorschau.py
└── Dashboards/
    ├── LernplanDashboard.py           ← ERSETZT deine bestehende Datei (Original + neuer "YouTube-Videos"-Tab)
    └── LernplanVideoImportPopup.py    ← komplett NEU
```

An `DLive bis zum Ende.py` (deiner Hauptdatei) ist **nichts zwingend** zu
ändern – das Feature hängt sich über den bestehenden `LernplanDashboard`-
Aufruf ein. Für die ID-Kollision empfehle ich zusätzlich die kleine
Änderung in **Abschnitt 5a**.

Separat, direkt im Projekt-Wurzelordner (neben `Lernvideo_Modul/`):
`diagnose_lernplaene.py` – ein einmaliges, rein lesendes Diagnose-Tool
(Abschnitt 5c).

## 2. Optionale Abhängigkeiten

TXT und Markdown funktionieren sofort. Für PDF/DOCX-Import:

```
pip install pypdf python-docx
```

Ohne diese Pakete bekommst du beim Versuch, eine PDF/DOCX-Datei zu
importieren, eine klare Fehlermeldung mit dem passenden `pip install`-
Befehl statt eines Absturzes – kein Zwang, sie vorab zu installieren.

Für die echten YouTube-Titel/Thumbnails/Kanalnamen wird beim Import kurz
`https://www.youtube.com/oembed` kontaktiert (kein API-Key nötig). Ohne
Internet oder bei nicht erreichbaren Videos greift automatisch der
Fallback-Titel `YouTube Video – <ID>` – nie ein erfundener Titel.

## 3. Wie es benutzt wird

Lernplan öffnen → Tab **„YouTube-Videos“** → **„+ Lernmaterial
importieren“** → Text einfügen oder Datei wählen → **„Videos
analysieren“** → Vorschau prüfen/korrigieren (abwählen, Titel/Abschnitt
ändern, ↑/↓ verschieben, entfernen) → **„Importieren“**.

## 4. Wo die Daten liegen

Ein JSON pro Lernplan unter `Daten/Lernplan_Ordner/Videos/<plan_id>.json`
– genau das gleiche "ein JSON pro Datensatz"-Muster wie beim Rest von
DLive (ToDos, Notizen, Hobbys, Lernpläne selbst). Bewusst **kein** SQLite
für diesen Teil, weil `LernplanCard` aktuell komplett JSON-basiert ist und
zwei Speicherarten für denselben Lernplan unnötige Redundanz wären.

## 5. Fix: Lernpläne teilten sich eine gemeinsame Videos-Datei

**Root Cause gefunden** (dank `Cards/LernplanCard.py`, die du mir
geschickt hast): `LernplanCard.__init__` setzt `.id` selbst **nicht** –
das muss aus `WidgetCard.__init__` über den `karten_id`-Parameter kommen.
Beide Stellen in deiner Hauptdatei, die eine NEUE `LernplanCard` anlegen
(`popup_neuer_lernplan()` und `notiz_als_lernplan_umsetzen()`), übergeben
**kein** `karten_id` – jede neue Karte hängt also komplett vom Default in
`Cards/WidgetCard.py` ab. Wird dieser Default nicht pro Objekt neu
erzeugt (z. B. ein Dataclass-/Funktions-Default, der nur einmal beim
Modul-Import ausgewertet wird, statt bei jedem Aufruf), bekommen ALLE so
angelegten Lernpläne exakt dieselbe, nicht-leere ID – und mein voriger
Fix (`if not plan_id: ...`) griff hier nicht, weil die ID ja nicht leer,
nur fälschlich identisch war. **Ich habe `Cards/WidgetCard.py` selbst
nicht** – ohne die kann ich das nicht an der eigentlichen Quelle
reparieren.

### a) Empfohlene Korrektur an der Quelle (2 Zeilen, Hauptdatei)

Unabhängig davon, was in `WidgetCard.py` genau passiert: Ein **explizit**
übergebenes Argument überschreibt IMMER einen Default, egal wie der
Default zustande kommt. Deshalb in der Hauptdatei ergänzen:

Ganz oben bei den Imports (falls noch nicht vorhanden):
```python
import uuid
```

In `popup_neuer_lernplan()`, bei der `LernplanCard(...)`-Erstellung:
```python
neuer_plan = LernplanCard(
    master=lernplankarten_frame_dasboard,
    lernplanname=name,
    aktuelles_fach=fach_entry.get().strip(),
    aktuelles_thema=thema_entry.get().strip(),
    fortschritt_prozent=0,
    karten_id=str(uuid.uuid4()),   # NEU
    on_delete=lernplan_loeschen,
    on_open=lernplan_oeffnen,
)
```

Und genauso in `notiz_als_lernplan_umsetzen()`:
```python
neuer_plan = LernplanCard(
    master=lernplankarten_frame_dasboard,
    lernplanname=titel,
    aktuelles_fach="",
    aktuelles_thema=inhalt[:120],
    fortschritt_prozent=0,
    karten_id=str(uuid.uuid4()),   # NEU
    on_delete=lernplan_loeschen,
    on_open=lernplan_oeffnen,
)
```

Das verhindert, dass NEUE Lernpläne überhaupt erst in die Kollision
laufen – unabhängig davon, was der genaue Bug in `WidgetCard.py` ist.

### b) Fix in `video_store.py` (bereits enthalten, wirkt auch OHNE a)

`stelle_stabile_plan_id_sicher()` erkennt jetzt zusätzlich zur
None/leer-ID auch **Kollisionen**: Trägt ein Lernplan eine ID, die
innerhalb der laufenden Sitzung bereits einem ANDEREN Plan-Objekt gehört,
wird zwangsweise eine neue, garantiert einmalige ID vergeben – der erste
Plan, der eine bestimmte ID benutzt, behält sie, jeder weitere mit
derselben Ausgangs-ID bekommt automatisch eine neue. Das greift auch dann,
wenn du Fix (a) nicht einbaust, korrigiert die Sache aber jedes Mal live
statt sie zu verhindern.

### c) Bekannter Nebeneffekt beider Fixes

Die bestehende Speicherlogik (`lernplan_speichern` in deiner Hauptdatei)
sucht die alte Datei über `plan.id` – zum Zeitpunkt des Speicherns ist das
aber schon die NEUE ID. Dadurch kann statt eines Updates der Original-
datei eine zusätzliche `Name (2).json` entstehen (dein Lernplaner würde
denselben Namen doppelt zeigen). DLive warnt dich jetzt direkt in der App
darauf, wenn das wahrscheinlich passiert ist. Zum Aufräumen liegt
**`diagnose_lernplaene.py`** bei (rein lesend, verändert nichts) – einfach
im Projektordner ausführen:
```
python diagnose_lernplaene.py
```
Meldet klar: welche Dateien sich eine ID teilen, und welche Namen
doppelt vorkommen (mit unterschiedlicher ID) – bei Duplikaten meist den
Eintrag mit 0 Videos/wenig Inhalt löschen, den anderen behalten.

### d) Für dich konkret

Bereits vermischte Video-Altdaten lassen sich nicht rückwirkend
automatisch den richtigen Plänen zuordnen – betroffene Lernpläne einmal
neu importieren (Duplikat-Erkennung greift trotzdem, doppelt importieren
schadet nicht).

**Falls du magst:** Schick mir `Cards/WidgetCard.py` – dann kann ich
genau bestätigen, was dort passiert, und den Fix bei Bedarf direkt an der
Quelle nachziehen statt nur drumherum abzusichern.

## 6. Video entfernen + Speicherort sehen

- **Video löschen:** Jede Videozeile im „YouTube-Videos“-Tab hat einen
  roten „Entfernen“-Button (mit Sicherheitsabfrage). Entfernt das Video
  dauerhaft aus genau diesem Lernplan – andere Lernpläne sind davon nicht
  betroffen.
- **Speicherort sichtbar:** Unter „+ Lernmaterial importieren“ zeigt eine
  Zeile den tatsächlichen Speicherort DIESES Lernplans an, z. B.:
  `📁 Videos dieses Lernplans liegen in: Daten/Lernplan_Ordner/Videos/<id>.json`
  Der Lernplanname wird zusätzlich informativ mit in die JSON-Datei
  geschrieben (`learning_plan_name`) – nur zur Übersicht beim manuellen
  Reinschauen; für die Zuordnung zählt weiterhin nur die ID.

## 7. Weitere bekannte Lücken / was ich nicht anfassen konnte

Mir liegt weiterhin **nicht** `Cards/WidgetCard.py` vor (die eigentliche
Quelle des `.id`-Verhaltens). Außerdem:

- Der Fortschrittsbalken **im neuen Videos-Tab** zählt nur Videos. Der
  Fortschritt in **„Übersicht“** (`plan.fortschritt_prozent`) bleibt wie
  bisher nur an `schritte` gekoppelt – die beiden sind aktuell getrennt.
  Willst du einen kombinierten Gesamtfortschritt (auch auf der
  Lernplan-Kachel), müsste `fortschritt_neu_berechnen()` in
  `Cards/LernplanCard.py` zusätzlich `video_store.lade_videodaten(self.id)`
  einbeziehen – sag Bescheid, dann verdrahte ich das direkt.
- Wird ein Lernplan über die Hauptdatei gelöscht (`lernplan_loeschen()`),
  bleibt aktuell die zugehörige `Videos/<plan_id>.json` liegen (verwaist).
  `video_store.loesche_videodaten(plan_id)` existiert bereits dafür und
  wird schon aufgerufen, wenn über den "Lernplan löschen"-Button *im
  Dashboard* gelöscht wird – für den Löschen-Button auf der
  Lernplaner-Übersichtsseite (Hauptdatei) müsste derselbe Aufruf noch in
  `lernplan_loeschen()` ergänzt werden.
- Abschnitts-Erkennung (Kapitelüberschriften) ist eine deterministische
  Heuristik (keine KI, wie gefordert) – bei sehr unaufgeräumten Dokumenten
  wird sie nicht perfekt sein. Getestet u. a. gegen das Beispieldokument
  aus der Anforderung.
- "Tagesansicht" (Punkt 15 der ursprünglichen Spec) ist bewusst NICHT
  gebaut – es gibt in der bestehenden App noch keine "Heute"-Ansicht, an
  die sich das anhängen ließe (auch `kalender_frame` ist bislang leer).
  Videos tragen aber schon alles Nötige dafür (`completed`, IDs), das
  lässt sich später ohne Datenmodell-Änderung ergänzen.

## 8. Was getestet wurde

- `test_lernvideo_modul.py` (liegt bei, 39 Checks): URL-Erkennung inkl.
  Query-Parametern, Ignorieren von Nicht-YouTube-Links, Reihenfolge,
  Abschnitts-Erkennung inkl. Fallback, leere/linkfreie Dokumente,
  TXT/MD/PDF/DOCX-Einlesen (inkl. gegen echte erzeugte Dateien – auch
  Word-Hyperlinks mit eigenem Linktext, sowohl in Absätzen als auch in
  Tabellenzellen), unbekanntes Dateiformat, Persistenz-Rundtrip,
  Fortschrittsberechnung, Abhaken/Rückgängig-Machen mit Persistenz,
  Duplikaterkennung (auch über drei verschiedene URL-Formen derselben
  ID), 50-Videos-Import, Plan-ID-Isolation (inkl. **des jetzt gemeldeten
  Kollisionsfalls**: zwei Pläne mit von Anfang an identischer, nicht-
  leerer ID), Video löschen, Speicherort-Pfad, Plan-Name-Mitspeicherung.
- Zusätzlich lokal (nicht Teil der Lieferung) mit einem virtuellen Display
  gegen ein echtes `customtkinter`-Fenster durchgespielt, inkl. exakt
  deines gemeldeten Szenarios (zwei Lernkarten mit identischer
  Ausgangs-ID) sowie des Diagnose-Tools gegen synthetische
  Kollisions-/Duplikat-Szenarien.
- **Nicht** testbar in dieser Umgebung: echte Netzwerk-Aufrufe gegen
  `youtube.com` (oEmbed/Thumbnails) – dafür fehlt hier der Zugriff auf die
  Domain. Fehlerbehandlung dafür ist aber vorhanden und mit simulierten
  Fehlern abgesichert.
