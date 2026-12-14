"""
Fitness-Datenmodell für DLive.

Enthält ausschließlich Datenklassen (keine Berechnungen, keine UI, kein
Dateizugriff) - das hält das Modell einfach und gut testbar. Berechnungen
(Volumen, 1RM, PRs, Statistiken, Zielfortschritt) leben in fitness_engine.py,
das Laden/Speichern in data_store.py. Das entspricht genau dem bestehenden
Muster von score_engine.py / data_store.py im HumanDevelopmentDashboard.

Alle Felder sind bewusst einfache Typen (str/float/int/bool/list), damit
sich die Daten verlustfrei nach JSON serialisieren lassen und später auch
maschinenlesbar für eine KI-Auswertung (Jarvis) sind - siehe Punkt 15 des
Fitness-Auftrags und fitness_engine.ki_kontext_zusammenfassung().
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
import uuid


def neue_id() -> str:
    """Erzeugt eine kurze, eindeutige ID für neue Fitness-Objekte."""
    return uuid.uuid4().hex[:12]


def jetzt_iso() -> str:
    """Aktueller Zeitstempel als ISO-String (Sekundengenauigkeit)."""
    return datetime.now().isoformat(timespec="seconds")


def heute_iso() -> str:
    """Heutiges Datum als ISO-String (YYYY-MM-DD)."""
    return datetime.now().date().isoformat()


# ---------------------------------------------------------------------------
# Vokabulare für Dropdowns/Filter in der UI. Bewusst einfache Listen statt
# Enum-Klassen, damit gespeicherte Werte reine, portable Strings bleiben.
# ---------------------------------------------------------------------------

MUSKELGRUPPEN: list[str] = [
    "Brust", "Rücken", "Schultern", "Bizeps", "Trizeps", "Unterarme",
    "Quadrizeps", "Beinbeuger", "Gesäß", "Waden", "Bauch", "Core",
]

EQUIPMENT_TYPEN: list[str] = [
    "Langhantel", "Kurzhantel", "Kabelzug", "Maschine",
    "Körpergewicht", "Widerstandsband",
]

BEWEGUNGSTYPEN: list[str] = ["Verbundübung", "Isolationsübung"]

SCHWIERIGKEITSGRADE: list[str] = ["Anfänger", "Fortgeschritten", "Profi"]

WORKOUT_STATUS: list[str] = ["geplant", "laufend", "abgeschlossen", "abgebrochen"]

ZIEL_TYPEN: list[str] = [
    "uebung_gewicht", "uebung_wiederholungen", "trainingsfrequenz",
    "trainingsanzahl", "volumen",
]


# ---------------------------------------------------------------------------
# Übungsdatenbank (Katalog-Eintrag, nicht workout-spezifisch)
# ---------------------------------------------------------------------------

@dataclass
class Uebung:
    id: str
    name: str
    muskelgruppe: str
    sekundaere_muskelgruppen: list[str] = field(default_factory=list)
    equipment: str = "Körpergewicht"
    bewegungstyp: str = "Verbundübung"
    schwierigkeitsgrad: str = "Anfänger"
    beschreibung: str = ""
    anleitung: list[str] = field(default_factory=list)
    tipps: list[str] = field(default_factory=list)
    haeufige_fehler: list[str] = field(default_factory=list)
    alternativen: list[str] = field(default_factory=list)
    ist_eigene: bool = False

    def to_dict(self) -> dict:
        return dict(
            id=self.id, name=self.name, muskelgruppe=self.muskelgruppe,
            sekundaere_muskelgruppen=list(self.sekundaere_muskelgruppen),
            equipment=self.equipment, bewegungstyp=self.bewegungstyp,
            schwierigkeitsgrad=self.schwierigkeitsgrad,
            beschreibung=self.beschreibung,
            anleitung=list(self.anleitung), tipps=list(self.tipps),
            haeufige_fehler=list(self.haeufige_fehler),
            alternativen=list(self.alternativen),
            ist_eigene=self.ist_eigene,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "Uebung":
        return cls(
            id=d["id"], name=d.get("name", ""),
            muskelgruppe=d.get("muskelgruppe", ""),
            sekundaere_muskelgruppen=list(d.get("sekundaere_muskelgruppen", [])),
            equipment=d.get("equipment", "Körpergewicht"),
            bewegungstyp=d.get("bewegungstyp", "Verbundübung"),
            schwierigkeitsgrad=d.get("schwierigkeitsgrad", "Anfänger"),
            beschreibung=d.get("beschreibung", ""),
            anleitung=list(d.get("anleitung", [])),
            tipps=list(d.get("tipps", [])),
            haeufige_fehler=list(d.get("haeufige_fehler", [])),
            alternativen=list(d.get("alternativen", [])),
            ist_eigene=bool(d.get("ist_eigene", False)),
        )


# ---------------------------------------------------------------------------
# Workout (geplant / laufend / abgeschlossen / abgebrochen)
# ---------------------------------------------------------------------------

@dataclass
class SatzEintrag:
    id: str
    gewicht_kg: float
    wiederholungen: int
    rir: Optional[float] = None
    erledigt: bool = False
    zeitstempel: Optional[str] = None
    notiz: str = ""

    def geschaetztes_1rm(self) -> float:
        """Epley-Formel: 1RM ≈ Gewicht × (1 + Wiederholungen / 30)."""
        if self.wiederholungen <= 0 or self.gewicht_kg <= 0:
            return 0.0
        if self.wiederholungen == 1:
            return round(self.gewicht_kg, 2)
        return round(self.gewicht_kg * (1 + self.wiederholungen / 30), 2)

    def volumen(self) -> float:
        return round(self.gewicht_kg * self.wiederholungen, 2)

    def to_dict(self) -> dict:
        return dict(
            id=self.id, gewicht_kg=self.gewicht_kg,
            wiederholungen=self.wiederholungen, rir=self.rir,
            erledigt=self.erledigt, zeitstempel=self.zeitstempel,
            notiz=self.notiz,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "SatzEintrag":
        return cls(
            id=d["id"], gewicht_kg=float(d.get("gewicht_kg", 0)),
            wiederholungen=int(d.get("wiederholungen", 0)),
            rir=d.get("rir"), erledigt=bool(d.get("erledigt", False)),
            zeitstempel=d.get("zeitstempel"), notiz=d.get("notiz", ""),
        )


@dataclass
class WorkoutUebung:
    id: str
    uebung_id: str
    uebung_name: str
    muskelgruppe: str = ""
    saetze: list[SatzEintrag] = field(default_factory=list)
    notiz: str = ""
    uebersprungen: bool = False

    def volumen(self) -> float:
        return round(sum(s.volumen() for s in self.saetze if s.erledigt), 2)

    def to_dict(self) -> dict:
        return dict(
            id=self.id, uebung_id=self.uebung_id, uebung_name=self.uebung_name,
            muskelgruppe=self.muskelgruppe,
            saetze=[s.to_dict() for s in self.saetze],
            notiz=self.notiz, uebersprungen=self.uebersprungen,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "WorkoutUebung":
        return cls(
            id=d["id"], uebung_id=d.get("uebung_id", ""),
            uebung_name=d.get("uebung_name", ""),
            muskelgruppe=d.get("muskelgruppe", ""),
            saetze=[SatzEintrag.from_dict(s) for s in d.get("saetze", [])],
            notiz=d.get("notiz", ""),
            uebersprungen=bool(d.get("uebersprungen", False)),
        )


@dataclass
class Workout:
    id: str
    name: str
    datum: str
    startzeit: Optional[str] = None
    endzeit: Optional[str] = None
    status: str = "geplant"
    plan_id: Optional[str] = None
    plan_name: Optional[str] = None
    uebungen: list[WorkoutUebung] = field(default_factory=list)
    notiz: str = ""

    def dauer_minuten(self) -> Optional[float]:
        if not self.startzeit or not self.endzeit:
            return None
        try:
            start = datetime.fromisoformat(self.startzeit)
            ende = datetime.fromisoformat(self.endzeit)
        except ValueError:
            return None
        return round((ende - start).total_seconds() / 60, 1)

    def volumen(self) -> float:
        return round(sum(u.volumen() for u in self.uebungen), 2)

    def anzahl_saetze(self, nur_erledigt: bool = True) -> int:
        return sum(
            len([s for s in u.saetze if (s.erledigt or not nur_erledigt)])
            for u in self.uebungen
        )

    def betroffene_muskelgruppen(self) -> list[str]:
        gruppen: list[str] = []
        for u in self.uebungen:
            if u.muskelgruppe and u.muskelgruppe not in gruppen and not u.uebersprungen:
                gruppen.append(u.muskelgruppe)
        return gruppen

    def to_dict(self) -> dict:
        return dict(
            id=self.id, name=self.name, datum=self.datum,
            startzeit=self.startzeit, endzeit=self.endzeit,
            status=self.status, plan_id=self.plan_id, plan_name=self.plan_name,
            uebungen=[u.to_dict() for u in self.uebungen], notiz=self.notiz,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "Workout":
        return cls(
            id=d["id"], name=d.get("name", "Training"),
            datum=d.get("datum", heute_iso()),
            startzeit=d.get("startzeit"), endzeit=d.get("endzeit"),
            status=d.get("status", "geplant"),
            plan_id=d.get("plan_id"), plan_name=d.get("plan_name"),
            uebungen=[WorkoutUebung.from_dict(u) for u in d.get("uebungen", [])],
            notiz=d.get("notiz", ""),
        )


# ---------------------------------------------------------------------------
# Trainingsplan
# ---------------------------------------------------------------------------

@dataclass
class TrainingsplanUebung:
    id: str
    uebung_id: str
    uebung_name: str
    ziel_saetze: int = 3
    ziel_wiederholungen_min: int = 8
    ziel_wiederholungen_max: int = 12
    ziel_gewicht_kg: Optional[float] = None
    ziel_rir: Optional[float] = None
    pausenzeit_sekunden: int = 90
    notiz: str = ""

    def to_dict(self) -> dict:
        return dict(
            id=self.id, uebung_id=self.uebung_id, uebung_name=self.uebung_name,
            ziel_saetze=self.ziel_saetze,
            ziel_wiederholungen_min=self.ziel_wiederholungen_min,
            ziel_wiederholungen_max=self.ziel_wiederholungen_max,
            ziel_gewicht_kg=self.ziel_gewicht_kg, ziel_rir=self.ziel_rir,
            pausenzeit_sekunden=self.pausenzeit_sekunden, notiz=self.notiz,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "TrainingsplanUebung":
        return cls(
            id=d["id"], uebung_id=d.get("uebung_id", ""),
            uebung_name=d.get("uebung_name", ""),
            ziel_saetze=int(d.get("ziel_saetze", 3)),
            ziel_wiederholungen_min=int(d.get("ziel_wiederholungen_min", 8)),
            ziel_wiederholungen_max=int(d.get("ziel_wiederholungen_max", 12)),
            ziel_gewicht_kg=d.get("ziel_gewicht_kg"),
            ziel_rir=d.get("ziel_rir"),
            pausenzeit_sekunden=int(d.get("pausenzeit_sekunden", 90)),
            notiz=d.get("notiz", ""),
        )


@dataclass
class Trainingsplan:
    id: str
    name: str
    beschreibung: str = ""
    uebungen: list[TrainingsplanUebung] = field(default_factory=list)
    erstellt_am: str = ""

    def to_dict(self) -> dict:
        return dict(
            id=self.id, name=self.name, beschreibung=self.beschreibung,
            uebungen=[u.to_dict() for u in self.uebungen],
            erstellt_am=self.erstellt_am,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "Trainingsplan":
        return cls(
            id=d["id"], name=d.get("name", "Plan"),
            beschreibung=d.get("beschreibung", ""),
            uebungen=[TrainingsplanUebung.from_dict(u) for u in d.get("uebungen", [])],
            erstellt_am=d.get("erstellt_am", ""),
        )


# ---------------------------------------------------------------------------
# Persönliche Rekorde
# ---------------------------------------------------------------------------

@dataclass
class PersoenlicherRekord:
    id: str
    uebung_id: str
    uebung_name: str
    typ: str          # max_gewicht | wiederholungsrekord | geschaetztes_1rm | volumen
    wert: float
    einheit: str
    datum: str
    workout_id: str
    kontext: str = ""

    def to_dict(self) -> dict:
        return dict(
            id=self.id, uebung_id=self.uebung_id, uebung_name=self.uebung_name,
            typ=self.typ, wert=self.wert, einheit=self.einheit,
            datum=self.datum, workout_id=self.workout_id, kontext=self.kontext,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "PersoenlicherRekord":
        return cls(
            id=d["id"], uebung_id=d.get("uebung_id", ""),
            uebung_name=d.get("uebung_name", ""), typ=d.get("typ", ""),
            wert=float(d.get("wert", 0)), einheit=d.get("einheit", ""),
            datum=d.get("datum", ""), workout_id=d.get("workout_id", ""),
            kontext=d.get("kontext", ""),
        )


# ---------------------------------------------------------------------------
# Fitnessziele
# ---------------------------------------------------------------------------

@dataclass
class Fitnessziel:
    id: str
    titel: str
    typ: str
    zielwert: float
    beschreibung: str = ""
    uebung_id: Optional[str] = None
    uebung_name: Optional[str] = None
    einheit: str = ""
    zeitraum_tage: Optional[int] = None
    erstellt_am: str = ""
    erreicht: bool = False
    erreicht_am: Optional[str] = None

    def to_dict(self) -> dict:
        return dict(
            id=self.id, titel=self.titel, typ=self.typ, zielwert=self.zielwert,
            beschreibung=self.beschreibung, uebung_id=self.uebung_id,
            uebung_name=self.uebung_name, einheit=self.einheit,
            zeitraum_tage=self.zeitraum_tage, erstellt_am=self.erstellt_am,
            erreicht=self.erreicht, erreicht_am=self.erreicht_am,
        )

    @classmethod
    def from_dict(cls, d: dict) -> "Fitnessziel":
        return cls(
            id=d["id"], titel=d.get("titel", "Ziel"),
            typ=d.get("typ", "volumen"), zielwert=float(d.get("zielwert", 0)),
            beschreibung=d.get("beschreibung", ""),
            uebung_id=d.get("uebung_id"), uebung_name=d.get("uebung_name"),
            einheit=d.get("einheit", ""), zeitraum_tage=d.get("zeitraum_tage"),
            erstellt_am=d.get("erstellt_am", ""),
            erreicht=bool(d.get("erreicht", False)),
            erreicht_am=d.get("erreicht_am"),
        )


# ---------------------------------------------------------------------------
# Körpermesswerte
# ---------------------------------------------------------------------------

@dataclass
class KoerperMesswert:
    id: str
    datum: str
    koerpergewicht_kg: Optional[float] = None
    notiz: str = ""

    def to_dict(self) -> dict:
        return dict(id=self.id, datum=self.datum,
                     koerpergewicht_kg=self.koerpergewicht_kg, notiz=self.notiz)

    @classmethod
    def from_dict(cls, d: dict) -> "KoerperMesswert":
        return cls(id=d["id"], datum=d.get("datum", ""),
                    koerpergewicht_kg=d.get("koerpergewicht_kg"),
                    notiz=d.get("notiz", ""))


# ---------------------------------------------------------------------------
# Achievements
# ---------------------------------------------------------------------------

@dataclass
class Achievement:
    id: str
    titel: str
    beschreibung: str
    freigeschaltet: bool = False
    freigeschaltet_am: Optional[str] = None
    fortschritt: float = 0.0

    def to_dict(self) -> dict:
        return dict(id=self.id, titel=self.titel, beschreibung=self.beschreibung,
                     freigeschaltet=self.freigeschaltet,
                     freigeschaltet_am=self.freigeschaltet_am,
                     fortschritt=self.fortschritt)

    @classmethod
    def from_dict(cls, d: dict) -> "Achievement":
        return cls(id=d["id"], titel=d.get("titel", ""),
                    beschreibung=d.get("beschreibung", ""),
                    freigeschaltet=bool(d.get("freigeschaltet", False)),
                    freigeschaltet_am=d.get("freigeschaltet_am"),
                    fortschritt=float(d.get("fortschritt", 0.0)))
