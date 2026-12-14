"""KalenderManager - lädt/speichert eigene Kalender-Events und sammelt
zusätzlich 'abgeleitete' Termine aus ToDo, HobbyTracker und Lernplaner, ohne
deren Daten zu duplizieren oder zu verändern (reine Lesezugriffe auf deren
bestehende JSON-Dateien)."""

import json
import uuid
from datetime import date
from pathlib import Path

from Kalender.kalender_utils import (
    kalender_dateiname_sicher, event_vorkommen, datum_parsen,
    KATEGORIE_FARBEN, STANDARD_FARBE,
)


class KalenderManager:
    def __init__(self, kalender_ordner: Path, todo_ordner: Path,
                 hobby_ordner: Path, lernplan_ordner: Path, todo_service=None):
        self.kalender_ordner = kalender_ordner
        self.kalender_ordner.mkdir(parents=True, exist_ok=True)
        self.todo_ordner = todo_ordner
        self.todo_service = todo_service
        self.hobby_ordner = hobby_ordner
        self.lernplan_ordner = lernplan_ordner

    # ------------------------------------------------------------------
    # Eigene Kalender-Events
    # ------------------------------------------------------------------
    def alle_events_roh(self) -> list:
        """Lädt alle gespeicherten Kalender-Events als (Dateipfad, Dict)-Paare."""
        ergebnisse = []
        for datei in sorted(self.kalender_ordner.glob("*.json")):
            try:
                with datei.open("r", encoding="utf-8") as f:
                    daten = json.load(f)
            except (json.JSONDecodeError, OSError):
                continue
            ergebnisse.append((datei, daten))
        return ergebnisse

    def event_speichern(self, event: dict) -> Path:
        if not event.get("id"):
            event["id"] = str(uuid.uuid4())

        alte_datei = self._datei_nach_id(event["id"])
        basis_name = kalender_dateiname_sicher(event.get("titel", ""))
        neuer_pfad = self.kalender_ordner / f"{basis_name}.json"
        zaehler = 2
        while neuer_pfad.exists() and neuer_pfad != alte_datei:
            try:
                with neuer_pfad.open("r", encoding="utf-8") as f:
                    vorhanden = json.load(f)
            except (json.JSONDecodeError, OSError):
                vorhanden = {}
            if vorhanden.get("id") == event["id"]:
                break
            neuer_pfad = self.kalender_ordner / f"{basis_name} ({zaehler}).json"
            zaehler += 1

        with neuer_pfad.open("w", encoding="utf-8") as f:
            json.dump(event, f, indent=4, ensure_ascii=False)

        if alte_datei is not None and alte_datei != neuer_pfad and alte_datei.exists():
            alte_datei.unlink()

        return neuer_pfad

    def event_loeschen(self, event: dict):
        datei = self._datei_nach_id(event.get("id"))
        if datei is not None and datei.exists():
            datei.unlink()

    def _datei_nach_id(self, event_id: str):
        if not event_id:
            return None
        for datei, daten in self.alle_events_roh():
            if daten.get("id") == event_id:
                return datei
        return None

    # ------------------------------------------------------------------
    # Zusammenführung für einen Zeitraum
    # ------------------------------------------------------------------
    def termine_im_zeitraum(self, von: date, bis: date) -> dict:
        """
        Gibt {datum: [eintraege]} zurück - für jeden Tag im Bereich eine
        Liste einheitlich aufgebauter Termine (eigenes Event, ToDo,
        Hobby-Training oder Lernplan-Schritt). Jeder Eintrag hat
        mindestens: quelle, titel, uhrzeit, kategorie, farbe, roh.
        Fehlerhafte/fehlende Dateien werden übersprungen, nie ein Crash.
        """
        ergebnis = {}

        def hinzufuegen(tag, eintrag):
            ergebnis.setdefault(tag, []).append(eintrag)

        for _, event in self.alle_events_roh():
            for tag in event_vorkommen(event, von, bis):
                hinzufuegen(tag, {
                    "quelle": "kalender",
                    # Phase 0 (10.12.2026): erledigte Termine mit Haken (nur Anzeige; „roh“ bleibt unverändert)
                    "titel": ("✔ " if event.get("erledigt") else "") + event.get("titel", "Ohne Titel"),
                    "uhrzeit": event.get("startzeit", ""),
                    "kategorie": event.get("kategorie", "Sonstiges"),
                    "farbe": event.get("farbe") or KATEGORIE_FARBEN.get(event.get("kategorie", ""), STANDARD_FARBE),
                    "roh": event,
                })

        if self.todo_service is not None:
            todo_eintraege = [
                vars(todo) for todo in self.todo_service.get_all_todos(status="aktiv")
            ]
        else:
            todo_eintraege = []
            if self.todo_ordner.exists():
                for datei in self.todo_ordner.glob("*.json"):
                    try:
                        with datei.open("r", encoding="utf-8") as f:
                            todo_eintraege.append(json.load(f))
                    except (json.JSONDecodeError, OSError):
                        continue

        for todo in todo_eintraege:
            tag = datum_parsen(todo.get("datum", ""))
            if tag and von <= tag <= bis:
                hinzufuegen(tag, {
                    "quelle": "todo",
                    "titel": f"\u2705 {todo.get('titel', 'ToDo')}",
                    "uhrzeit": todo.get("uhrzeit", ""),
                    "kategorie": "Termine",
                    "farbe": KATEGORIE_FARBEN.get("Termine", STANDARD_FARBE),
                    "roh": todo,
                })

        if self.hobby_ordner.exists():
            for datei in self.hobby_ordner.glob("*.json"):
                try:
                    with datei.open("r", encoding="utf-8") as f:
                        hobby = json.load(f)
                except (json.JSONDecodeError, OSError):
                    continue
                for eintrag in hobby.get("training_log", []):
                    tag = datum_parsen(eintrag.get("datum", ""))
                    if tag and von <= tag <= bis:
                        hinzufuegen(tag, {
                            "quelle": "hobby",
                            "titel": f"\U0001F3C5 {hobby.get('hobbyname', 'Hobby')}",
                            "uhrzeit": "",
                            "kategorie": "Hobby",
                            "farbe": KATEGORIE_FARBEN.get("Hobby", STANDARD_FARBE),
                            "roh": hobby,
                        })

        if self.lernplan_ordner.exists():
            for datei in self.lernplan_ordner.glob("*.json"):
                try:
                    with datei.open("r", encoding="utf-8") as f:
                        plan = json.load(f)
                except (json.JSONDecodeError, OSError):
                    continue
                for schritt in plan.get("schritte", []):
                    tag = datum_parsen(schritt.get("faellig_am", ""))
                    if tag and von <= tag <= bis:
                        haken = "\u2705" if schritt.get("erledigt") else "\U0001F9E0"
                        hinzufuegen(tag, {
                            "quelle": "lernplan",
                            "titel": f"{haken} {schritt.get('text', 'Lernschritt')}",
                            "uhrzeit": "",
                            "kategorie": "Lernen",
                            "farbe": KATEGORIE_FARBEN.get("Lernen", STANDARD_FARBE),
                            "roh": {"plan": plan, "schritt": schritt},
                        })

        for tag in ergebnis:
            ergebnis[tag].sort(key=lambda e: e.get("uhrzeit") or "99:99")

        return ergebnis