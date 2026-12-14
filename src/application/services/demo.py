"""Demo-Modus (E41): DLife mit erfundenen Beispieldaten – streng getrennt von den echten Daten.

* Eigener Ordner (``demo_ordner``): installiert ``%LOCALAPPDATA%/DLife/Demo``, tragbar ``<Paket>/Demo``, Entwicklung
  ``<Programm>/Demo`` (von Git ignoriert). Erkennbar an der Markierung ``.dlife_demo``.
* Die Beispieldaten erzeugt ein eigener Prozess, dessen Datenordner auf den Demo-Ordner zeigt – der laufende DLife-Prozess
  mit echten Daten schreibt nie etwas davon. Die Demo-App läuft ebenfalls als eigener Prozess (``DLIVE_DEMO=1``) und ist
  überall deutlich als DEMO gekennzeichnet.
* „Zurücksetzen“ löscht ausschließlich einen Ordner mit Demo-Markierung und erzeugt den Ausgangszustand neu.
* Alle Namen und Inhalte sind erfunden; keine echten Personen, Schulen, Adressen oder Zugangsdaten.

Aufruf (vom Programm selbst): ``python -m src.application.services.demo erzeugen <Ordner>``
"""
from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from src.core import paths

MARKE = ".dlife_demo"
UMGEBUNG = "DLIVE_DEMO"
ORDNER_UMGEBUNG = "DLIFE_DEMO_ORDNER"          # nur für Tests
PROFILNAME = "Alex (Demo)"
_KEIN_FENSTER = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class DemoFehler(RuntimeError):
    pass


def ist_demo() -> bool:
    return os.environ.get(UMGEBUNG) == "1"


def demo_ordner() -> Path:
    eigener = os.environ.get(ORDNER_UMGEBUNG, "").strip()
    if eigener:
        return Path(eigener)
    art = paths.installationsart()
    if art == "installiert":
        return paths.standard_datenordner_installiert().parent / "Demo"
    if art == "tragbar":
        return paths.app_root().parent / "Demo"
    return paths.app_root() / "Demo"


def bereit(ordner: Path | None = None) -> bool:
    return ((ordner or demo_ordner()) / MARKE).is_file()


def _sicher_loeschen(ordner: Path) -> None:
    """Nur einen Demo-Ordner (mit Markierung) – niemals echte Daten."""
    ordner = Path(ordner)
    if not ordner.exists():
        return
    if not (ordner / MARKE).is_file():
        raise DemoFehler(f"„{ordner}“ ist kein Demo-Ordner (Markierung fehlt) – es wird nichts gelöscht.")
    echte = paths.base_data_dir().resolve()
    if ordner.resolve() == echte or echte.is_relative_to(ordner.resolve()):
        raise DemoFehler("Der Demo-Ordner darf nicht der echte Datenordner sein.")
    shutil.rmtree(ordner)


def _umgebung(ordner: Path) -> dict[str, str]:
    gesperrt = {"DLIVE_SESSION_TOKEN", "DLIVE_DATA_DIR", "DLIVE_BASE_DIR", "DLIVE_WIDGET_BENUTZER"}
    umgebung = {k: v for k, v in os.environ.items() if k not in gesperrt}
    umgebung.update({"DLIVE_BASE_DIR": str(ordner), "DLIVE_DATA_DIR": str(ordner), UMGEBUNG: "1",
                     "PYTHONUTF8": "1"})
    return umgebung


def vorbereiten(ordner: Path | None = None, *, neu: bool = False, python: str | None = None) -> Path:
    """Erzeugt die Beispieldaten (in einem eigenen Prozess), falls noch nicht vorhanden oder ``neu``."""
    ordner = Path(ordner or demo_ordner())
    if neu:
        _sicher_loeschen(ordner)
    if bereit(ordner):
        return ordner
    if ordner.exists() and any(ordner.iterdir()):
        raise DemoFehler(f"„{ordner}“ ist nicht leer und kein Demo-Ordner – bitte einen leeren Ordner verwenden.")
    ergebnis = subprocess.run([python or sys.executable, "-m", "src.application.services.demo", "erzeugen", str(ordner)],
                              cwd=str(paths.app_root()), env=_umgebung(ordner), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180, creationflags=_KEIN_FENSTER, check=False)
    if ergebnis.returncode != 0 or not bereit(ordner):
        raise DemoFehler("Die Demo konnte nicht vorbereitet werden: " + (ergebnis.stderr or ergebnis.stdout)[-400:])
    return ordner


def starten(ordner: Path | None = None, *, python: str | None = None) -> subprocess.Popen:
    """Startet DLife im Demo-Modus als eigenen Prozess (eigenes Fenster, eigene Daten)."""
    ordner = vorbereiten(ordner, python=python)
    interpreter = Path(python or sys.executable)
    if os.name == "nt" and interpreter.name.lower() == "python.exe" and interpreter.with_name("pythonw.exe").exists():
        interpreter = interpreter.with_name("pythonw.exe")
    return subprocess.Popen([str(interpreter), str(paths.app_root() / "DLive bis zum Ende.py")],
                            cwd=str(paths.app_root()), env=_umgebung(ordner), close_fds=True)


# --------------------------------------------------------------------------- Beispieldaten
def _json(datei: Path, daten: dict) -> None:
    datei.parent.mkdir(parents=True, exist_ok=True)
    datei.write_text(json.dumps(daten, ensure_ascii=False, indent=2), encoding="utf-8")


def erzeugen(ordner: Path, heute: date | None = None) -> dict[str, int]:
    """Legt erfundene Beispieldaten an. Muss in einem Prozess laufen, dessen Datenordner ``ordner`` ist."""
    ordner = Path(ordner).resolve()
    if paths.user_data_dir().resolve() != ordner:
        raise DemoFehler("Beispieldaten nur in einem Prozess, dessen Datenordner der Demo-Ordner ist.")
    heute = heute or date.today()
    zufall = random.Random(41)
    ordner.mkdir(parents=True, exist_ok=True)
    zaehler: dict[str, int] = {}

    from src.application.services.todo_service import ToDoDTO, ToDoService
    todos = ToDoService()
    for titel, tage, prio, kategorie in (("Mathe-Hausaufgaben S. 42, Nr. 3–7", 0, "hoch", "Schule"),
                                         ("Referat Klimawandel – Gliederung", 2, "mittel", "Schule"),
                                         ("Laufschuhe zum Training mitnehmen", 1, "niedrig", "Sport"),
                                         ("Bewerbung Ferienjob abschicken", 4, "hoch", "Privat"),
                                         ("Vokabeln Englisch Unit 4", 0, "mittel", "Lernen")):
        todos.add_todo(ToDoDTO(titel=titel, datum=(heute + timedelta(days=tage)).isoformat(), prioritaet=prio,
                               kategorie=kategorie, beschreibung="Beispiel aus dem Demo-Modus."))
    zaehler["aufgaben"] = 5

    from src.application.services.note_service import NoteDTO, NoteService
    notizen = NoteService()
    for titel, inhalt, tags in (
            ("Ideen für das Referat", "• Ursachen des Klimawandels\n• Folgen für Deutschland\n• Was jeder tun kann",
             "schule, referat"),
            ("Trainingsplan Sommer", "Montag Laufen, Mittwoch Kraft, Freitag Fußball.", "sport"),
            ("Bücherliste", "1. Tschick\n2. Die Welle\n3. Momo", "lesen")):
        notizen.add_note(NoteDTO(titel=titel, inhalt=inhalt, tags=tags))
    zaehler["notizen"] = 3

    from Kalender.kalender_utils import KATEGORIE_FARBEN, STANDARD_FARBE
    for titel, tage, start, ende, kategorie in (("Mathe-Klassenarbeit", 6, "08:00", "09:30", "Schule"),
                                                ("Fußballtraining", 1, "17:00", "18:30", "Training"),
                                                ("Zahnarzt", 9, "15:15", "15:45", "Termine"),
                                                ("Lerngruppe Physik", 3, "16:00", "17:30", "Lernen")):
        _json(ordner / "Kalender_Ordner" / f"{titel}.json", {
            "id": f"demo-{zufall.randrange(10 ** 8)}", "titel": titel, "beschreibung": "Beispieltermin (Demo)",
            "datum": (heute + timedelta(days=tage)).isoformat(), "startzeit": start, "endzeit": ende,
            "kategorie": kategorie, "farbe": KATEGORIE_FARBEN.get(kategorie, STANDARD_FARBE), "prioritaet": "mittel",
            "ort": "", "erinnerung_minuten_vorher": None,
            "erinnerung_gezeigt_am": [], "notiz_pfad": None, "notiz_titel": "",
            "wiederholung": {"typ": "keine", "wochentage": [], "enddatum": ""}})
    zaehler["termine"] = 4

    for name, definition, ziel, abstand, dauer in (
            ("Gitarre", "Akustikgitarre seit 2 Jahren", "Ein Lied komplett spielen", 3, 30),
            ("Fotografie", "Natur- und Stadtfotos", "Fotowettbewerb der Schule", 7, 60),
            ("Programmieren", "Python und kleine Spiele", "Eigene App bauen", 4, 45)):
        log = [{"datum": (heute - timedelta(days=tag)).isoformat(), "dauer_minuten": dauer + zufall.randrange(-10, 15),
                "notiz": "Beispiel (Demo)"} for tag in range(1, 40, abstand)]
        _json(ordner / "Hobby_Ordner" / f"{name}.json", {
            "typ": "hobby", "id": f"demo-hobby-{name.lower()}", "hobbyname": name, "definition": definition,
            "ziele": ziel, "warum_begonnen": "Macht Spaß (Demo)", "training_log": log, "notizen": ""})
    zaehler["hobbys"] = 3

    _json(ordner / "Lernplan_Ordner" / "Mathe – Brüche.json", {
        "typ": "lernplan", "id": "demo-lernplan-brueche", "lernplanname": "Mathe – Brüche",
        "aktuelles_fach": "Mathematik", "aktuelles_thema": "Brüche addieren", "fortschritt_prozent": 40,
        "notizen": "Vor der Klassenarbeit alles einmal wiederholen.",
        "module": [{"id": "m1", "titel": "Grundlagen", "ziele": ["Brüche erkennen und kürzen"], "zeitraum": "Woche 1"},
                   {"id": "m2", "titel": "Rechnen", "ziele": ["Brüche addieren und subtrahieren"], "zeitraum": "Woche 2"}],
        "schritte": [{"text": "Erklärvideo ansehen", "modul": "m1", "erledigt": True, "art": "thema"},
                     {"text": "Übungsblatt Kürzen", "modul": "m1", "erledigt": True, "art": "praxis"},
                     {"text": "Brüche gleichnamig machen", "modul": "m2", "erledigt": False, "art": "thema"},
                     {"text": "Probeklausur", "modul": "m2", "erledigt": False, "art": "praxis"}]})
    zaehler["lernplaene"] = 1

    from Dashboards.BesteSchule import notenverlauf as nv
    from Dashboards.BesteSchule import schulziele
    verlauf = nv.Notenverlauf(ordner)
    faecher = {"Mathematik": 2.3, "Deutsch": 2.0, "Englisch": 1.7, "Biologie": 2.7, "Geschichte": 2.0,
               "Physik": 3.0, "Kunst": 1.3, "Sport": 1.0, "Informatik": 1.7, "Chemie": 3.3}
    anzahl = 0
    # 8 Noten je Fach über ~15 Monate: 5 im letzten Schuljahr, 3 in den letzten drei Monaten – mit Tendenzen wie im
    # Zeugnis („2+“, „3-“), damit Verlauf und Fächervergleich wie echte Noten aussehen (Video, E41)
    for fach, mitte in faecher.items():
        for nummer, vor_tagen in enumerate((455, 395, 335, 255, 195, 88, 52, 16)):
            datum = min(heute - timedelta(days=vor_tagen + zufall.randrange(0, 10)), heute - timedelta(days=1))
            while datum.month in (7, 8):             # Sommerferien: keine Noten
                datum -= timedelta(days=20)
            roh = mitte + zufall.uniform(-0.7, 0.7) - nummer * 0.04
            ganz = max(1, min(6, round(roh)))
            tendenz = "+" if roh - ganz < -0.17 and ganz > 1 else "-" if roh - ganz > 0.17 and ganz < 6 else ""
            verlauf.eintragen(fach=fach, wert_text=f"{ganz}{tendenz}", datum=datum,
                              art="KA" if nummer % 2 == 0 else "Test", bezeichnung="Beispielnote (Demo)", heute=heute)
            anzahl += 1
    ziele = schulziele.ZielSpeicher(ordner)
    for fach, wert in (("Mathematik", "2"), ("Physik", "2,5")):
        ziele.hinzufuegen(schulziele.ziel_anlegen(fach, wert, (heute + timedelta(days=120)).strftime("%d.%m.%Y"),
                                                  heute=heute))
    zaehler["noten"], zaehler["schulziele"] = anzahl, 2

    from Dashboards.FitnessDashboard import mock_data
    from Dashboards.FitnessDashboard.data_store import FitnessDataStore
    from Dashboards.FitnessDashboard.models import (
        Fitnessziel,
        Trainingsplan,
        TrainingsplanUebung,
        neue_id,
    )
    random.seed(41)
    fitness = FitnessDataStore(ordner)
    mock_data.testdaten_erzeugen(fitness, 10)
    fitness.plan_speichern(Trainingsplan(id=neue_id(), name="Ganzkörper (Demo)", beschreibung="3× pro Woche",
                                         uebungen=[TrainingsplanUebung(id=neue_id(), uebung_id=u, uebung_name=n)
                                                   for u, n in (("brust_bankdruecken", "Bankdrücken"),
                                                                ("quadrizeps_kniebeugen", "Kniebeugen"),
                                                                ("ruecken_kabelrudern", "Kabelrudern"))]))
    fitness.ziel_speichern(Fitnessziel(id=neue_id(), titel="3 Trainings pro Woche", typ="trainingsfrequenz",
                                       zielwert=3, zeitraum_tage=7))
    zaehler["trainings"] = 10

    from src.application.services.ersteinrichtung import Ersteinrichtung
    stand = Ersteinrichtung(ordner)
    stand.profilname_setzen(PROFILNAME)
    stand.abschliessen()
    _json(ordner / MARKE, {"erstellt": datetime.now().replace(microsecond=0).isoformat(), "inhalt": zaehler,
                           "hinweis": "Erfundene Beispieldaten des DLife-Demo-Modus – keine echten Daten."})
    return zaehler


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "erzeugen":
        print(json.dumps(erzeugen(Path(sys.argv[2])), ensure_ascii=False))
    else:
        sys.exit("Aufruf: python -m src.application.services.demo erzeugen <Ordner>")
