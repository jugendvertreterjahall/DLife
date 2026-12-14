# DLive Fitness – Integrationsanleitung

Diese Anleitung beschreibt, wie die neue Fitness-Sektion in dein
bestehendes Hauptprogramm (`DLive_bis_zum_Ende.py` bzw. deine reguläre
Hauptdatei) eingehängt wird. Sie folgt bewusst demselben Muster wie das
bestehende `HumanDevelopmentDashboard` – die Integration ist entsprechend
kurz.

## 1. Dateien einfügen

Kopiere den kompletten Ordner `FitnessDashboard/` (alle `.py`-Dateien,
`__init__.py`, `test_fitness_engine.py`, diese Anleitung) in deinen
bestehenden `Dashboards/`-Ordner, also:

```
Dashboards/
├── HumanDevelopmentDashboard/   (unverändert, bestehend)
├── HobbyDashboard.py            (unverändert, bestehend)
├── LernplanDashboard.py         (unverändert, bestehend)
└── FitnessDashboard/            (neu)
    ├── __init__.py
    ├── models.py
    ├── exercise_database.py
    ├── data_store.py
    ├── fitness_engine.py
    ├── ui_kit.py
    ├── charts.py
    ├── workout_tracker_frame.py
    ├── exercise_browser_frame.py
    ├── plan_editor_frame.py
    ├── progress_frame.py
    ├── history_frame.py
    ├── goals_frame.py
    ├── ui_dashboard_frame.py
    ├── mock_data.py
    ├── test_fitness_engine.py
    ├── lokaler_funktionstest.py
    └── INTEGRATION_GUIDE.md     (diese Datei)
```

Keine bestehende Datei wird dabei verändert oder ersetzt. Neue
Abhängigkeiten werden nicht benötigt – es wird ausschließlich
`customtkinter`/`tkinter` verwendet (kein `matplotlib`, da im übrigen
DLive-Code nicht genutzt), Diagramme zeichnet `charts.py` direkt auf
einem `tkinter.Canvas`.

## 2. Import ergänzen

Suche im Hauptprogramm die bestehende Zeile:

```python
from Dashboards.HumanDevelopmentDashboard import HumanDevelopmentDashboard
```

und ergänze direkt danach:

```python
from Dashboards.FitnessDashboard import FitnessDashboard
```

## 3. Den bisherigen Gym-Platzhalter ersetzen

Aktuell wird `gym_frame` als leerer Platzhalter angelegt (nur ein
Kopfbereich mit Begrüßungstext, sonst ohne Funktion). Ersetze genau
diesen Block:

```python
gym_frame = ctk.CTkFrame(window, fg_color=FARBE_HINTERGRUND, corner_radius=0, height=800, width=1200)
gym_frame.grid(row=2, column=1, sticky="nsew", padx=10)
# ... (Kopfbereich/Begrüßungslabel) ...
gym_frame.grid_forget()
```

durch:

```python
fitness_frame = FitnessDashboard(
    window, data_pfad=Data_Pfad, farbe_hintergrund=FARBE_HINTERGRUND,
    farbe_sidebar=FARBE_SIDEBAR, corner_radius=0, height=800, width=1200,
)
fitness_frame.grid(row=2, column=1, sticky="nsew", padx=10)
fitness_frame.grid_forget()


def _fitness_starten():
    app.show_frame(fitness_frame)
    fitness_frame.refresh()
```

(Die Umbenennung von `gym_frame` zu `fitness_frame` ist optional, aber
empfohlen – die Fitness-Sektion ist jetzt weit mehr als der alte
Gym-Platzhalter. Wenn du den alten Namen `gym_frame` behalten willst,
funktioniert das genauso; passe dann nur Schritt 4 entsprechend an.)

## 4. Sidebar-Eintrag umbiegen

Im `seitenbuttons`-Dictionary steht aktuell:

```python
seitenbuttons = {
    "Start": human_development_frame,
    ...
    "Trainig/Gym/etc.": gym_frame,
    ...
}
```

Ändere den Eintrag zu:

```python
    "Fitness": fitness_frame,
```

Und in der Schleife direkt darunter, die `_human_development_starten`
für `"Start"` speziell behandelt:

```python
for seite, frame in seitenbuttons.items():
    if seite == "Start":
        befehl = _human_development_starten
    elif seite == "Fitness":
        befehl = _fitness_starten
    else:
        befehl = lambda f=frame: app.show_frame(f)
    ...
```

Damit wird beim Öffnen der Fitness-Sektion – genau wie beim Start-Screen
– automatisch `refresh()` aufgerufen und die Daten neu geladen.

## 5. (Optional) Live-Farbwechsel

Falls du möchtest, dass ein Wechsel der Akzentfarbe zur Laufzeit auch den
Fitness-Bereich sofort mit einfärbt (nicht erst nach einem Neustart),
ergänze `fitness_frame` in der `HINTERGRUND_WIDGETS`-Liste, genau wie es
bei `human_development_frame` gehandhabt wird. Das färbt den äußeren
Rahmen live um; die Akzentfarben der Karten/Buttons innerhalb der
Fitness-Sektion (`ui_kit.py`) sind fest definiert und würden dafür separat
angepasst werden müssen – das ist bewusst nicht umgesetzt, da es über den
eigentlichen Auftrag hinausgeht.

## 6. Fertig – Daten liegen unter `Daten/Fitness_Ordner/`

Beim ersten Start legt `FitnessDataStore` automatisch
`Daten/Fitness_Ordner/` mit den Unterordnern `Workouts/`,
`Trainingsplaene/`, `Ziele/`, `Eigene_Uebungen/` sowie den gesammelten
Dateien `rekorde.json`, `koerpermesswerte.json` und `achievements.json`
an – exakt neben deinen bestehenden `Hobby_Ordner`, `Lernplan_Ordner`
usw. Es wird an keiner Stelle `sqlite3` verwendet.

---

## Architekturüberblick

| Datei | Verantwortlichkeit |
|---|---|
| `models.py` | Reine Datenklassen (Workout, Satz, Übung, Plan, Ziel, PR, Achievement) |
| `exercise_database.py` | Fest hinterlegter Übungskatalog (~50 Übungen, alle Muskelgruppen) + Suche/Filter |
| `data_store.py` | JSON-Persistenz (Datei-pro-Eintrag für Workouts/Pläne/Ziele/eigene Übungen, gesammelte Dateien für PRs/Körperwerte/Achievements) |
| `fitness_engine.py` | Sämtliche Berechnungen: Volumen, 1RM, PR-Erkennung, Zielfortschritt, Achievement-Freischaltung, Zeitraum-Statistiken, KI-Kontext-Zusammenfassung |
| `ui_kit.py` / `charts.py` | Gemeinsame Styling-Bausteine bzw. Canvas-Diagramme |
| `workout_tracker_frame.py` | Der Live-Trainings-Ablauf (Kernstück, Punkt 5/17 des Auftrags) |
| `exercise_browser_frame.py` | Übungsdatenbank-Browser + eigene Übungen anlegen |
| `plan_editor_frame.py` | Trainingsplan-Liste + Editor |
| `progress_frame.py` | Statistiken, Diagramme, Muskelgruppen-Analyse |
| `history_frame.py` | Trainingshistorie (Liste + Detail) |
| `goals_frame.py` | Ziele + Achievements |
| `ui_dashboard_frame.py` | `FitnessDashboard` – die Klasse, die im Hauptprogramm eingebunden wird |
| `mock_data.py` | **Nur** zum manuellen Testen – wird nirgends automatisch aufgerufen |
| `test_fitness_engine.py` | 30 automatisierte Tests für die Berechnungslogik (siehe unten) |
| `lokaler_funktionstest.py` | Ein einzelner Skript-Durchlauf, der die komplette Oberfläche in einem Temp-Ordner durchklickt (kein pytest nötig) |

## Tests selbst ausführen

```bash
pip install pytest          # falls noch nicht vorhanden
cd Dashboards
python -m pytest FitnessDashboard/test_fitness_engine.py -v
```

Alle 30 Tests decken Kernrechnungen ab (Epley-1RM-Formel, PR-Erkennung
inkl. "kein Rekord beim allerersten Mal", Zielfortschritt anhand des
Beispiels aus dem Auftrag, Trainingsserien mit Lücken, Persistenz inkl.
Umbenennen ohne Karteileichen).

Zusätzlich kannst du direkt (ohne pytest) die komplette Oberfläche
automatisiert durchklicken lassen – erzeugt ein Training, trägt Sätze
über die echten Eingabefelder ein, schließt es ab, prüft die
PR-Erkennung im Abschluss-Dialog, legt einen Plan und ein Ziel an –
alles in einem Temp-Ordner, deine echten Daten bleiben unberührt:

```bash
python Dashboards/FitnessDashboard/lokaler_funktionstest.py
```

## Was bewusst (noch) nicht umgesetzt ist

Ehrlich gesagt, statt es zu verstecken:

- **Muskelgruppen-Analyse ist ein Balkendiagramm, keine anatomische
  Körperdarstellung.** Eine echte Körpersilhouette bräuchte eigene
  Grafik-Assets, die nicht vorlagen. Das Balkendiagramm zeigt dieselbe
  Information (Volumen/Frequenz je Muskelgruppe) fachlich korrekt.
- **Kein Kalender-/Ziel-/Habit-/Benachrichtigungssystem angebunden**,
  weil es das in der hochgeladenen Codebasis noch nicht als echtes
  System gibt (`kalender_frame` ist aktuell ein leerer Platzhalter). Die
  Fitness-Sektion hat stattdessen einen eigenen, vollwertigen
  Ziele-Bereich; sobald DLive einen echten Kalender bekommt, lässt sich
  das leicht anbinden, da jedes Workout ein echtes `datum`-Feld trägt.
- **`Cards/GymCard.py` wurde nicht angefasst**, da diese Datei nicht Teil
  des Uploads war und ich das Basisklassen-Interface (`WidgetCard`) nicht
  kenne. Die alte Karte läuft unabhängig weiter; falls du sie an die
  neue Fitness-Sektion anbinden möchtest (z.B. eine Kurzübersicht als
  Karte), schick mir `Cards/WidgetCard.py` und `Cards/GymCard.py` und
  ich baue das sauber ein.
- **KI-Auswertung (Punkt 15) ist vorbereitet, aber nicht an Jarvis
  angebunden**: `fitness_engine.ki_kontext_zusammenfassung()` liefert
  bereits eine strukturierte, maschinenlesbare Zusammenfassung (Volumen
  je Muskelgruppe, aktuelle Serie, letzte Rekorde, aktive Ziele). Das ist
  bewusst der Ansatzpunkt für eine spätere Anbindung an
  `KI_Module/ki_manager.py` (`frage_ki`) – nicht selbst gebaut, weil das
  über den Fitness-Auftrag hinausgeht.
- **Wearable-/Smartwatch-Integration**: nicht umgesetzt (dafür gibt es
  noch keine Datenquelle) – die Architektur (saubere Datenklassen,
  getrennte Persistenz-/Berechnungsschicht) verhindert aber nicht, das
  später zu ergänzen.
