"""Eigene Schulziele (E37 F7, 12.12.2026) – ehrlich bewertet, nie vorschnell.

Ein Ziel heißt: „<Fach oder Gesamtschnitt> mit Schnitt X oder besser bis <Datum>“ (Zeitraum: ab Beginn des
Schuljahres, in dem das Zieldatum liegt – oder ab einem eigenen Startdatum). Grundlage sind die Noten im Notenverlauf
(selbst eingetragen oder von beste.schule übernommen; ausgeblendete zählen nicht).

Bewertung:
* Bis einschließlich zum Zieldatum: immer „in Bearbeitung“ – mit dem aktuellen Stand und ob er im Moment reicht. Nie
  „nicht erreicht“, solange noch Noten kommen können, und nie „erreicht“ aus Zwischenständen (eine einzelne gute Note
  ist kein erreichtes Ziel).
* Nach dem Zieldatum: „erreicht“ nur, wenn der Schnitt im Zeitraum passt UND auf mindestens ``MINDEST_NOTEN`` Noten
  beruht; „nicht erreicht“, wenn er nicht passt (ebenfalls mit genug Noten); sonst „nicht bewertbar“.
Gespeichert wird je Konto unter ``<data_pfad>/BesteSchule_Ordner/schulziele.json`` (atomar).
"""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import noten_logik
from . import notenverlauf as nv

MINDEST_NOTEN = 3
GESAMT = "Gesamtschnitt"
ERREICHT, IN_BEARBEITUNG, NICHT_ERREICHT, NICHT_BEWERTBAR = "erreicht", "in Bearbeitung", "nicht erreicht", "nicht bewertbar"
SYMBOL = {ERREICHT: "✓", IN_BEARBEITUNG: "…", NICHT_ERREICHT: "✗", NICHT_BEWERTBAR: "?"}


class ZielFehler(ValueError):
    """Eingabe für ein Ziel ist ungültig – die Meldung ist für den Nutzer gedacht."""


@dataclass(frozen=True)
class Ziel:
    id: str
    fach: str                    # Fachname oder GESAMT
    zielwert: float              # Note 1–6 („X oder besser“ heißt: Schnitt ≤ X)
    bis: date
    seit: date | None = None     # None: Beginn des Schuljahres von „bis“
    erstellt: str = ""

    @property
    def beginn(self) -> date:
        if self.seit is not None:
            return self.seit
        jahr = self.bis.year if self.bis.month >= 8 else self.bis.year - 1
        return date(jahr, 8, 1)

    def beschreibung(self, system: str = "noten") -> str:
        punkte = noten_logik.punkte_aus_note(self.zielwert)
        punkte_text = f"{round(punkte)}" if abs(punkte - round(punkte)) < 0.01 else noten_logik.punkte_text(punkte)
        ziel = (f"{punkte_text} Punkte oder mehr" if system == "punkte"
                else f"Schnitt {noten_logik.note_text(self.zielwert)} oder besser")
        return f"{self.fach}: {ziel} bis {self.bis:%d.%m.%Y}"


@dataclass(frozen=True)
class Bewertung:
    status: str
    aktuell: float | None        # Schnitt im Zeitraum (Note 1–6)
    anzahl: int                  # Noten im Zeitraum
    text: str


def _schnitt(ziel: Ziel, leistungen: Iterable[nv.Leistung]) -> tuple[float | None, int]:
    im_zeitraum = [l for l in leistungen if not l.ausgeblendet and l.datum and ziel.beginn <= l.datum <= ziel.bis
                   and (ziel.fach == GESAMT or l.fach == ziel.fach)]
    faecher = noten_logik.fach_uebersicht([l.als_note() for l in im_zeitraum])
    schnitt = noten_logik.gesamtschnitt(faecher) if ziel.fach == GESAMT else (faecher[0].schnitt if faecher else None)
    return schnitt, len(im_zeitraum)


def _wert(wert: float | None, system: str) -> str:
    if wert is None:
        return "–"
    if system == "punkte":
        return f"{noten_logik.punkte_text(noten_logik.punkte_aus_note(wert))} P."
    return noten_logik.note_text(wert)


def bewerten(ziel: Ziel, leistungen: Iterable[nv.Leistung], heute: date, system: str = "noten") -> Bewertung:
    aktuell, anzahl = _schnitt(ziel, leistungen)
    passt = aktuell is not None and round(aktuell, 2) <= round(ziel.zielwert, 2)
    if heute <= ziel.bis:
        tage = (ziel.bis - heute).days
        rest = "heute ist der letzte Tag" if tage == 0 else f"noch {tage} Tag{'e' if tage != 1 else ''}"
        if aktuell is None:
            return Bewertung(IN_BEARBEITUNG, None, 0, f"Noch keine Noten im Zeitraum – {rest}.")
        stand = "reicht im Moment" if passt else "reicht im Moment noch nicht"
        return Bewertung(IN_BEARBEITUNG, aktuell, anzahl,
                         f"Aktuell {_wert(aktuell, system)} aus {anzahl} Note{'n' if anzahl != 1 else ''} – {stand}; "
                         f"{rest}. Bewertet wird erst nach dem Zieldatum.")
    if anzahl < MINDEST_NOTEN:
        return Bewertung(NICHT_BEWERTBAR, aktuell, anzahl,
                         f"Nur {anzahl} Note{'n' if anzahl != 1 else ''} im Zeitraum – für eine faire Bewertung braucht es "
                         f"mindestens {MINDEST_NOTEN}.")
    ergebnis = f"{_wert(aktuell, system)} aus {anzahl} Noten (Ziel: {_wert(ziel.zielwert, system)})."
    return Bewertung(ERREICHT if passt else NICHT_ERREICHT, aktuell, anzahl, ergebnis)


def ziel_anlegen(fach: str, zielwert_text: str, bis_text: str, *, system: str = "noten", seit_text: str = "",
                 heute: date | None = None) -> Ziel:
    """Prüft die Eingaben (Meldungen für den Nutzer) und baut das Ziel – gespeichert wird erst mit ``ZielSpeicher``."""
    fach = " ".join(str(fach).split())
    if not fach:
        raise ZielFehler("Bitte ein Fach oder den Gesamtschnitt wählen.")
    try:
        zielwert, _punkte = nv.wert_lesen(zielwert_text, system)
    except ValueError as exc:
        raise ZielFehler(str(exc)) from exc
    bis, seit = _datum(bis_text, "Zieldatum"), (_datum(seit_text, "Startdatum") if str(seit_text).strip() else None)
    if seit is not None and seit > bis:
        raise ZielFehler("Das Startdatum liegt nach dem Zieldatum.")
    if heute is not None and bis < heute:
        raise ZielFehler("Das Zieldatum liegt in der Vergangenheit – ein Ziel gilt für die Zukunft.")
    return Ziel(id=uuid.uuid4().hex[:12], fach=fach, zielwert=float(zielwert), bis=bis, seit=seit,
                erstellt=datetime.now().replace(microsecond=0).isoformat())


def _datum(text: str, name: str) -> date:
    for muster in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(text).strip(), muster).date()
        except ValueError:
            continue
    raise ZielFehler(f"{name} bitte als TT.MM.JJJJ angeben (z. B. 29.01.2027).")


class ZielSpeicher:
    def __init__(self, data_pfad: str | os.PathLike[str]):
        self.datei = Path(data_pfad) / nv.UNTERORDNER / "schulziele.json"

    def _roh(self) -> list:
        """Gespeicherte Einträge; eine beschädigte Datei meldet ``ZielFehler`` (wird nie still überschrieben)."""
        if not self.datei.exists():
            return []
        try:
            roh = json.loads(self.datei.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ZielFehler("Die gespeicherten Ziele sind nicht lesbar – die Datei bleibt unverändert "
                             f"({self.datei.name}).") from exc
        return roh if isinstance(roh, list) else []

    def alle(self) -> list[Ziel]:
        try:
            roh = self._roh()
        except ZielFehler:
            return []
        ziele = []
        for eintrag in roh:
            with contextlib.suppress(KeyError, TypeError, ValueError):
                ziele.append(Ziel(id=str(eintrag["id"]), fach=str(eintrag["fach"]), zielwert=float(eintrag["zielwert"]),
                                  bis=date.fromisoformat(eintrag["bis"]),
                                  seit=date.fromisoformat(eintrag["seit"]) if eintrag.get("seit") else None,
                                  erstellt=str(eintrag.get("erstellt", ""))))
        return sorted(ziele, key=lambda z: (z.bis, z.fach.casefold()))

    def _schreiben(self, ziele: list[Ziel]) -> None:
        self.datei.parent.mkdir(parents=True, exist_ok=True)
        daten: list[dict[str, Any]] = [{**asdict(z), "bis": z.bis.isoformat(), "seit": z.seit.isoformat() if z.seit else None}
                                       for z in ziele]
        fd, tmp = tempfile.mkstemp(dir=self.datei.parent, prefix=".schulziele_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as datei:
                json.dump(daten, datei, ensure_ascii=False, indent=1)
            os.replace(tmp, self.datei)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def hinzufuegen(self, ziel: Ziel) -> None:
        self._roh()                                  # beschädigt → Fehler statt Überschreiben
        self._schreiben([*self.alle(), ziel])

    def entfernen(self, ziel_id: str) -> bool:
        self._roh()
        vorher = self.alle()
        nachher = [z for z in vorher if z.id != ziel_id]
        if len(nachher) == len(vorher):
            return False
        self._schreiben(nachher)
        return True
