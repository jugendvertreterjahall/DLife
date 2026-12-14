"""
Persistenzschicht für die Fitness-Sektion.

Folgt genau dem bestehenden DLive-Muster (siehe hobby_speichern() im
Hauptprogramm): jeder Eintrag wird als einzelne JSON-Datei unter einem
Unterordner von Daten/ gespeichert, der Dateiname wird aus dem Namen des
Eintrags abgeleitet (mit Kollisionsbehandlung bei Namensgleichheit), die
eindeutige ID steht zusätzlich im Dateiinhalt und dient beim Umbenennen
zur Wiedererkennung ("keine Karteileichen").

Für persönliche Rekorde, Körpermesswerte und den Achievement-Status wird
dagegen je eine gesammelte JSON-Datei verwendet, da das keine eigenständig
benannten/umbenennbaren Objekte sind, sondern fortlaufende Messreihen bzw.
ein einzelner Zustand - siehe Punkt 18: "Passe das an die bestehende
DLive-Datenbank an, keine unnötige zweite Datenbank erzeugen." Es kommt
bewusst kein sqlite3 zum Einsatz (obwohl im Hauptprogramm importiert):
DLive speichert durchgängig als JSON-Dateien, sqlite3 wird dort aktuell
nirgends tatsächlich genutzt.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Optional, TypeVar

from .models import (
    Workout, Trainingsplan, Fitnessziel, PersoenlicherRekord,
    KoerperMesswert, Achievement, Uebung,
)

T = TypeVar("T")

UNGUELTIGE_DATEIZEICHEN = r'\/:*?"<>|'


def _sicherer_dateiname(name: str) -> str:
    name = (name or "").strip() or "Ohne Namen"
    for zeichen in UNGUELTIGE_DATEIZEICHEN:
        name = name.replace(zeichen, "_")
    return name


def _datei_nach_id(ordner: Path, objekt_id: str) -> Optional[Path]:
    if not objekt_id or not ordner.exists():
        return None
    for datei in ordner.glob("*.json"):
        try:
            with datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
        except (json.JSONDecodeError, OSError):
            continue
        if daten.get("id") == objekt_id:
            return datei
    return None


def _freier_dateipfad(ordner: Path, name: str, objekt_id: str) -> Path:
    basis_name = _sicherer_dateiname(name)
    pfad = ordner / f"{basis_name}.json"
    zaehler = 2
    while pfad.exists():
        try:
            with pfad.open("r", encoding="utf-8") as f:
                vorhandene = json.load(f)
        except (json.JSONDecodeError, OSError):
            vorhandene = {}
        if vorhandene.get("id") == objekt_id:
            return pfad
        pfad = ordner / f"{basis_name} ({zaehler}).json"
        zaehler += 1
    return pfad


def _objekt_speichern(ordner: Path, objekt, name_attr: str) -> None:
    ordner.mkdir(parents=True, exist_ok=True)
    alte_datei = _datei_nach_id(ordner, objekt.id)
    name = getattr(objekt, name_attr)
    neuer_pfad = _freier_dateipfad(ordner, name, objekt.id)
    with neuer_pfad.open("w", encoding="utf-8") as f:
        json.dump(objekt.to_dict(), f, ensure_ascii=False, indent=2)
    if alte_datei is not None and alte_datei != neuer_pfad and alte_datei.exists():
        alte_datei.unlink()


def _objekt_loeschen(ordner: Path, objekt_id: str) -> None:
    datei = _datei_nach_id(ordner, objekt_id)
    if datei and datei.exists():
        datei.unlink()


def _alle_laden(ordner: Path, from_dict_fn: Callable[[dict], T]) -> list[T]:
    ergebnisse: list[T] = []
    if not ordner.exists():
        return ergebnisse
    for datei in sorted(ordner.glob("*.json")):
        try:
            with datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
            ergebnisse.append(from_dict_fn(daten))
        except (json.JSONDecodeError, OSError, KeyError):
            continue
    return ergebnisse


class FitnessDataStore:
    """Bündelt alle Lese-/Schreibzugriffe der Fitness-Sektion auf Daten/.

    Wird mit dem zentralen Data_Pfad von DLive erzeugt (wie
    HumanDevelopmentDashboard es über data_pfad bereits tut), legt darunter
    einen eigenen 'Fitness_Ordner' an und fasst sonst keinen anderen
    Bereich von Daten/ an.
    """

    def __init__(self, data_pfad: Path):
        self.basis = Path(data_pfad) / "Fitness_Ordner"
        self.workouts_ordner = self.basis / "Workouts"
        self.plaene_ordner = self.basis / "Trainingsplaene"
        self.ziele_ordner = self.basis / "Ziele"
        self.eigene_uebungen_ordner = self.basis / "Eigene_Uebungen"
        self.rekorde_datei = self.basis / "rekorde.json"
        self.koerpermesswerte_datei = self.basis / "koerpermesswerte.json"
        self.achievements_datei = self.basis / "achievements.json"
        self.basis.mkdir(parents=True, exist_ok=True)

    # -- Workouts --------------------------------------------------------
    def workout_speichern(self, workout: Workout) -> None:
        _objekt_speichern(self.workouts_ordner, workout, "name")

    def workout_loeschen(self, workout_id: str) -> None:
        _objekt_loeschen(self.workouts_ordner, workout_id)

    def alle_workouts(self) -> list[Workout]:
        return _alle_laden(self.workouts_ordner, Workout.from_dict)

    # -- Trainingspläne ----------------------------------------------------
    def plan_speichern(self, plan: Trainingsplan) -> None:
        _objekt_speichern(self.plaene_ordner, plan, "name")

    def plan_loeschen(self, plan_id: str) -> None:
        _objekt_loeschen(self.plaene_ordner, plan_id)

    def alle_plaene(self) -> list[Trainingsplan]:
        return _alle_laden(self.plaene_ordner, Trainingsplan.from_dict)

    # -- Ziele -------------------------------------------------------------
    def ziel_speichern(self, ziel: Fitnessziel) -> None:
        _objekt_speichern(self.ziele_ordner, ziel, "titel")

    def ziel_loeschen(self, ziel_id: str) -> None:
        _objekt_loeschen(self.ziele_ordner, ziel_id)

    def alle_ziele(self) -> list[Fitnessziel]:
        return _alle_laden(self.ziele_ordner, Fitnessziel.from_dict)

    # -- Eigene Übungen ------------------------------------------------------
    def eigene_uebung_speichern(self, uebung: Uebung) -> None:
        _objekt_speichern(self.eigene_uebungen_ordner, uebung, "name")

    def eigene_uebung_loeschen(self, uebung_id: str) -> None:
        _objekt_loeschen(self.eigene_uebungen_ordner, uebung_id)

    def alle_eigenen_uebungen(self) -> list[Uebung]:
        return _alle_laden(self.eigene_uebungen_ordner, Uebung.from_dict)

    # -- Persönliche Rekorde (eine gesammelte Datei) ------------------------
    def rekorde_laden(self) -> dict:
        """Liefert {"bestwerte": {uebung_id: {...}}, "verlauf": [PR-dicts]}."""
        if not self.rekorde_datei.exists():
            return {"bestwerte": {}, "verlauf": []}
        try:
            with self.rekorde_datei.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {"bestwerte": {}, "verlauf": []}

    def rekorde_speichern(self, bestwerte: dict, verlauf: list[PersoenlicherRekord]) -> None:
        self.basis.mkdir(parents=True, exist_ok=True)
        daten = {"bestwerte": bestwerte, "verlauf": [r.to_dict() for r in verlauf]}
        with self.rekorde_datei.open("w", encoding="utf-8") as f:
            json.dump(daten, f, ensure_ascii=False, indent=2)

    def rekord_verlauf(self) -> list[PersoenlicherRekord]:
        daten = self.rekorde_laden()
        return [PersoenlicherRekord.from_dict(r) for r in daten.get("verlauf", [])]

    # -- Körpermesswerte (eine gesammelte Datei) ----------------------------
    def koerpermesswerte_laden(self) -> list[KoerperMesswert]:
        if not self.koerpermesswerte_datei.exists():
            return []
        try:
            with self.koerpermesswerte_datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
            return [KoerperMesswert.from_dict(d) for d in daten]
        except (json.JSONDecodeError, OSError):
            return []

    def koerpermesswert_hinzufuegen(self, messwert: KoerperMesswert) -> None:
        self.basis.mkdir(parents=True, exist_ok=True)
        alle = [m for m in self.koerpermesswerte_laden() if m.id != messwert.id]
        alle.append(messwert)
        alle.sort(key=lambda m: m.datum)
        with self.koerpermesswerte_datei.open("w", encoding="utf-8") as f:
            json.dump([m.to_dict() for m in alle], f, ensure_ascii=False, indent=2)

    # -- Achievements (eine gesammelte Datei, Zustand) ----------------------
    def achievements_laden(self) -> list[Achievement]:
        if not self.achievements_datei.exists():
            return []
        try:
            with self.achievements_datei.open("r", encoding="utf-8") as f:
                daten = json.load(f)
            return [Achievement.from_dict(d) for d in daten]
        except (json.JSONDecodeError, OSError):
            return []

    def achievements_speichern(self, achievements: list[Achievement]) -> None:
        self.basis.mkdir(parents=True, exist_ok=True)
        with self.achievements_datei.open("w", encoding="utf-8") as f:
            json.dump([a.to_dict() for a in achievements], f, ensure_ascii=False, indent=2)
