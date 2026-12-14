"""Notenverlauf (E30 Phase 1.1, 10.12.2026): lokale, unveränderliche Notenhistorie und Auswertungen über die Zeit.

Warum: beste.schule liefert nur den aktuellen Stand (ältere Schuljahre verschwinden, Korrekturen ersetzen Werte), und
ohne Konto gab es in DLive gar keine Noten. Jetzt gilt:

* Jede Leistung (Fach, Wert, Datum, Schuljahr, Halbjahr, Art, Gewicht) liegt lokal in einer Datei, die nur ERGÄNZT
  wird (JSON Lines, eine Zeile je Fassung). Korrigieren und Ausblenden sind neue Fassungen – nichts wird überschrieben
  oder gelöscht, jede frühere Fassung bleibt nachlesbar.
* Quellen: selbst eingetragene Noten und – falls verbunden – jede von beste.schule geladene Note (Schlüssel = API-ID).
  Verschwindet eine Note später aus der API, bleibt sie im Verlauf. API-Noten lassen sich hier nur ausblenden; ändert
  beste.schule eine Note, entsteht eine neue Fassung.
* Auswertungen ohne GUI: laufender Schnitt je Fach über die Zeit (je Schuljahr neu begonnen), Gesamtverlauf,
  Schuljahresvergleich – mit Filtern (Schuljahr, Halbjahr, Art) und ein-/ausgeblendeten Fächern. Die Schnittregeln
  (Gewichte, Klassenarbeiten/Sonstige, Tendenzen) kommen unverändert aus ``noten_logik``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, fields, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import noten_logik

UNTERORDNER = "BesteSchule_Ordner"          # derselbe Ordner wie die Zugangsdaten des Moduls (config.py)
DATEINAME = "notenverlauf.jsonl"
EINSTELLUNGEN = "notenverlauf_einstellungen.json"
QUELLE_MANUELL, QUELLE_API = "manuell", "beste.schule"
SYSTEME = ("noten", "punkte")
ARTEN = {"ka": "Klassenarbeit", "so": "Sonstige", "test": "Test", "muendlich": "Mündlich", "referat": "Referat"}
_HALBJAHR_RE = re.compile(r"\b([12])\.\s*halbjahr\b", re.IGNORECASE)
# Felder, deren Änderung eine neue Fassung ist (Verwaltungsfelder wie version/erfasst_am zählen nicht)
_INHALT = ("fach", "wert_text", "wert", "punkte", "datum", "art", "bezeichnung", "gewicht", "schuljahr", "halbjahr")


# ------------------------------------------------------------------ Schuljahr und Halbjahr
def schuljahr_von(tag: date) -> str:
    """Schuljahr ab 1. August: 10.12.2026 → „2026/27“, 10.03.2027 → „2026/27“, 01.08.2027 → „2027/28“."""
    start = tag.year if tag.month >= 8 else tag.year - 1
    return f"{start}/{(start + 1) % 100:02d}"


def halbjahr_von(tag: date) -> int:
    """1. Halbjahr August bis Januar, 2. Halbjahr Februar bis Juli (übliche Zeugnistermine)."""
    return 1 if tag.month >= 8 or tag.month == 1 else 2


def wert_lesen(text: str, system: str) -> tuple[float, float]:
    """„2+“, „2,5“, „11“ → (Note 1–6 mit eingerechneter Tendenz, Punkte 0–15) – gleiche Regeln wie ``noten_logik``.
    ValueError bei Werten außerhalb des gewählten Systems."""
    paar = noten_logik._zahl_und_tendenz(str(text or ""))
    if paar is None:
        raise ValueError("Bitte eine Note wie „2“, „2+“ oder „2,5“ eingeben (Punkte: 0 bis 15).")
    zahl, tendenz = paar
    if system == "punkte":
        if tendenz or not 0 <= zahl <= 15:
            raise ValueError("Punkte gehen von 0 bis 15 (ohne + oder −).")
        return (17 - zahl) / 3, zahl
    if not 1 <= zahl <= 6:
        raise ValueError("Noten gehen von 1 bis 6 (Punkte stellst du unter „Notensystem“ ein).")
    wert = zahl - (tendenz * noten_logik.TENDENZ_WERT if noten_logik.TENDENZEN_ZAEHLEN else 0)
    wert = min(6.0, max(1.0, wert))
    return wert, noten_logik.punkte_aus_note(wert)


def _jetzt() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------------ Datensatz
@dataclass(frozen=True)
class Leistung:
    schluessel: str                 # „lokal:<id>“ oder „bs:<API-ID>“ – über alle Fassungen gleich
    fach: str
    wert_text: str                  # wie eingegeben bzw. geliefert („2+“, „11“)
    wert: float                     # Note 1–6 (bei Punkten (17 − P) / 3 wie in noten_logik)
    punkte: float
    datum: date | None
    art: str = ""                   # „KA“, „SO“, „Test“ … (Klassenarbeit = „KA“ wie bei beste.schule)
    bezeichnung: str = ""
    gewicht: float = 1.0
    schuljahr: str = ""
    halbjahr: int | None = None
    quelle: str = QUELLE_MANUELL
    version: int = 1
    erfasst_am: str = ""
    ausgeblendet: bool = False

    def als_note(self) -> noten_logik.Note:
        return noten_logik.Note(fach=self.fach, wert_text=self.wert_text, wert=self.wert, punkte=self.punkte,
                                gewicht=self.gewicht, art=self.art, bezeichnung=self.bezeichnung, datum=self.datum)

    def als_zeile(self) -> dict[str, Any]:
        zeile = {feld.name: getattr(self, feld.name) for feld in fields(self)}
        zeile["datum"] = self.datum.isoformat() if self.datum else None
        return zeile

    @classmethod
    def aus_zeile(cls, daten: dict[str, Any]) -> Leistung:
        werte = {feld.name: daten[feld.name] for feld in fields(cls) if feld.name in daten}
        werte["datum"] = date.fromisoformat(werte["datum"]) if werte.get("datum") else None
        werte["wert"], werte["punkte"] = float(werte["wert"]), float(werte["punkte"])
        werte["gewicht"] = float(werte.get("gewicht", 1.0))
        werte["version"] = int(werte.get("version", 1))
        if not str(werte.get("schluessel") or "").strip() or not str(werte.get("fach") or "").strip():
            raise ValueError("Zeile ohne Schlüssel oder Fach")
        return cls(**werte)

    def inhalt(self) -> tuple:
        return tuple(getattr(self, name) for name in _INHALT)

    @property
    def art_name(self) -> str:
        return noten_logik.art_text(self.art)


# ------------------------------------------------------------------ Speicher (nur anhängen)
class Notenverlauf:
    """Unveränderliche Notenhistorie eines Nutzers unter ``<data_pfad>/BesteSchule_Ordner/notenverlauf.jsonl``."""

    def __init__(self, data_pfad: str | os.PathLike[str]):
        self.ordner = Path(data_pfad) / UNTERORDNER
        self.datei = self.ordner / DATEINAME
        self.defekte_zeilen = 0
        self._lock = threading.RLock()

    # -- Lesen
    def _fassungen(self) -> list[Leistung]:
        if not self.datei.exists():
            return []
        fassungen, defekt = [], 0
        with self.datei.open("r", encoding="utf-8") as datei:
            for zeile in datei:
                if not zeile.strip():
                    continue
                try:
                    fassungen.append(Leistung.aus_zeile(json.loads(zeile)))
                except (ValueError, KeyError, TypeError):
                    defekt += 1          # unlesbare Zeile (z. B. Abbruch beim Schreiben) – überspringen, nie löschen
        self.defekte_zeilen = defekt
        return fassungen

    def aktuell(self, *, mit_ausgeblendeten: bool = False) -> list[Leistung]:
        """Die jeweils neueste Fassung jeder Leistung, nach Datum sortiert (ohne Datum zuletzt)."""
        with self._lock:
            neueste: dict[str, Leistung] = {}
            for fassung in self._fassungen():
                bisher = neueste.get(fassung.schluessel)
                if bisher is None or fassung.version >= bisher.version:
                    neueste[fassung.schluessel] = fassung
        liste = [l for l in neueste.values() if mit_ausgeblendeten or not l.ausgeblendet]
        return sorted(liste, key=lambda l: (l.datum is None, l.datum or date.min, l.fach.casefold()))

    def historie(self, schluessel: str) -> list[Leistung]:
        """Alle Fassungen einer Leistung, älteste zuerst."""
        with self._lock:
            return sorted((f for f in self._fassungen() if f.schluessel == schluessel), key=lambda f: f.version)

    def faecher(self) -> list[str]:
        return sorted({l.fach for l in self.aktuell()}, key=str.casefold)

    # -- Schreiben (ausschließlich anhängen)
    def _anhaengen(self, leistungen: Iterable[Leistung]) -> None:
        zeilen = [json.dumps(l.als_zeile(), ensure_ascii=False) + "\n" for l in leistungen]
        if not zeilen:
            return
        self.ordner.mkdir(parents=True, exist_ok=True)
        with self.datei.open("a", encoding="utf-8", newline="\n") as datei:
            datei.writelines(zeilen)
            datei.flush()
            os.fsync(datei.fileno())

    def _aktuelle_fassung(self, schluessel: str) -> Leistung:
        fassung = next((l for l in self.aktuell(mit_ausgeblendeten=True) if l.schluessel == schluessel), None)
        if fassung is None:
            raise KeyError(f"Keine Leistung mit dem Schlüssel {schluessel}")
        return fassung

    def eintragen(self, *, fach: str, wert_text: str, datum: date, art: str = "", bezeichnung: str = "",
                  gewicht: float = 1.0, halbjahr: int | None = None, system: str = "noten",
                  heute: date | None = None) -> Leistung:
        """Selbst eingetragene Note (geprüft) als neue Leistung."""
        fach = " ".join(str(fach or "").split())
        if not fach:
            raise ValueError("Bitte ein Fach angeben.")
        if not isinstance(datum, date):
            raise TypeError("datum muss ein date sein")
        if datum > (heute or date.today()):
            raise ValueError("Das Datum liegt in der Zukunft.")
        gewicht = float(gewicht)
        if not 0 < gewicht <= 10:
            raise ValueError("Das Gewicht muss zwischen 0 und 10 liegen.")
        if halbjahr not in (None, 1, 2):
            raise ValueError("Halbjahr ist 1 oder 2.")
        wert, punkte = wert_lesen(wert_text, system)
        leistung = Leistung(
            schluessel=f"lokal:{uuid.uuid4().hex[:12]}", fach=fach, wert_text=str(wert_text).strip(), wert=wert,
            punkte=punkte, datum=datum, art=str(art or "").strip(), bezeichnung=str(bezeichnung or "").strip(),
            gewicht=gewicht, schuljahr=schuljahr_von(datum), halbjahr=halbjahr or halbjahr_von(datum),
            quelle=QUELLE_MANUELL, version=1, erfasst_am=_jetzt(),
        )
        with self._lock:
            self._anhaengen([leistung])
        return leistung

    def korrigieren(self, schluessel: str, *, system: str = "noten", heute: date | None = None,
                    **aenderungen: Any) -> Leistung:
        """Selbst eingetragene Note korrigieren → neue Fassung (die alte bleibt in der Historie). Gleiche Werte →
        keine neue Fassung. Noten von beste.schule ändert nur beste.schule."""
        erlaubt = {"fach", "wert_text", "datum", "art", "bezeichnung", "gewicht", "halbjahr"}
        if set(aenderungen) - erlaubt:
            raise ValueError(f"Nicht änderbar: {', '.join(sorted(set(aenderungen) - erlaubt))}")
        with self._lock:
            alt = self._aktuelle_fassung(schluessel)
            if alt.quelle != QUELLE_MANUELL:
                raise PermissionError("Noten von beste.schule lassen sich hier nur ausblenden.")
            neu_werte: dict[str, Any] = {}
            if "fach" in aenderungen:
                neu_werte["fach"] = " ".join(str(aenderungen["fach"] or "").split())
                if not neu_werte["fach"]:
                    raise ValueError("Bitte ein Fach angeben.")
            if "wert_text" in aenderungen:
                neu_werte["wert_text"] = str(aenderungen["wert_text"]).strip()
                neu_werte["wert"], neu_werte["punkte"] = wert_lesen(neu_werte["wert_text"], system)
            if "datum" in aenderungen:
                datum = aenderungen["datum"]
                if not isinstance(datum, date) or datum > (heute or date.today()):
                    raise ValueError("Bitte ein gültiges Datum (nicht in der Zukunft) angeben.")
                neu_werte["datum"], neu_werte["schuljahr"] = datum, schuljahr_von(datum)
                neu_werte["halbjahr"] = halbjahr_von(datum)
            if aenderungen.get("halbjahr") is not None:
                if aenderungen["halbjahr"] not in (1, 2):
                    raise ValueError("Halbjahr ist 1 oder 2.")
                neu_werte["halbjahr"] = aenderungen["halbjahr"]
            for feld in ("art", "bezeichnung"):
                if feld in aenderungen:
                    neu_werte[feld] = str(aenderungen[feld] or "").strip()
            if "gewicht" in aenderungen:
                neu_werte["gewicht"] = float(aenderungen["gewicht"])
                if not 0 < neu_werte["gewicht"] <= 10:
                    raise ValueError("Das Gewicht muss zwischen 0 und 10 liegen.")
            neu = replace(alt, **neu_werte)
            if neu.inhalt() == alt.inhalt():
                return alt
            neu = replace(neu, version=alt.version + 1, erfasst_am=_jetzt())
            self._anhaengen([neu])
            return neu

    def ausblenden(self, schluessel: str, ausgeblendet: bool = True) -> Leistung:
        """Aus Auswertungen nehmen (oder zurückholen) – als neue Fassung, nie gelöscht."""
        with self._lock:
            alt = self._aktuelle_fassung(schluessel)
            if alt.ausgeblendet == ausgeblendet:
                return alt
            neu = replace(alt, ausgeblendet=ausgeblendet, version=alt.version + 1, erfasst_am=_jetzt())
            self._anhaengen([neu])
            return neu

    def aus_beste_schule_uebernehmen(self, noten_roh: Iterable[Any], system: str | None = None) -> dict[str, int]:
        """Geladene /grades-Einträge übernehmen: neue anlegen, von beste.schule geänderte als neue Fassung (eine
        Ausblendung bleibt erhalten), verschwundene bleiben unverändert im Verlauf. → Zähler je Fall."""
        zaehler = {"neu": 0, "geaendert": 0, "unveraendert": 0, "ohne_wert": 0}
        geladen = list(_api_leistungen(noten_roh, system or noten_logik.NOTENSYSTEM, zaehler))
        with self._lock:
            bestand = {l.schluessel: l for l in self.aktuell(mit_ausgeblendeten=True)}
            neue_fassungen = []
            for leistung in geladen:
                alt = bestand.get(leistung.schluessel)
                if alt is None:
                    neue_fassungen.append(leistung)
                    zaehler["neu"] += 1
                elif alt.inhalt() != leistung.inhalt():
                    neue_fassungen.append(replace(leistung, version=alt.version + 1, ausgeblendet=alt.ausgeblendet))
                    zaehler["geaendert"] += 1
                else:
                    zaehler["unveraendert"] += 1
            self._anhaengen(neue_fassungen)
        return zaehler

    # -- Einstellungen (nur das Notensystem für selbst eingetragene Noten)
    def notensystem(self) -> str:
        try:
            system = json.loads((self.ordner / EINSTELLUNGEN).read_text(encoding="utf-8")).get("notensystem")
        except (OSError, ValueError, AttributeError):
            system = None
        if system in SYSTEME:
            return system
        return "punkte" if any(l.punkte > 0 and l.wert_text.strip().isdigit() and int(l.wert_text) > 6
                               for l in self.aktuell()) else "noten"

    def notensystem_setzen(self, system: str) -> None:
        if system not in SYSTEME:
            raise ValueError(f"Notensystem ist eines von {SYSTEME}")
        self.ordner.mkdir(parents=True, exist_ok=True)
        (self.ordner / EINSTELLUNGEN).write_text(json.dumps({"notensystem": system}), encoding="utf-8")


def _api_leistungen(noten_roh: Iterable[Any], system: str, zaehler: dict[str, int]) -> Iterable[Leistung]:
    """/grades-Einträge → Leistungen mit stabilem Schlüssel (wie ``noten_logik.parse_noten``, zusätzlich ID und
    Halbjahr aus dem Zeitraum („interval“) der API, sonst aus dem Datum)."""
    eintraege = [noten_logik._flach(e) for e in (noten_roh or []) if isinstance(e, dict)]
    paare = [(e, noten_logik._zahl_und_tendenz(e.get("value"))) for e in eintraege]
    if system == "auto":
        system = "punkte" if any(p and p[0] > 6 for _e, p in paare) else "noten"
    erfasst = _jetzt()
    for eintrag, paar in paare:
        if paar is None:
            zaehler["ohne_wert"] += 1           # z. B. „entschuldigt“ – kein Notenwert
            continue
        wert_text = noten_logik._text(eintrag.get("value")) or str(eintrag.get("value"))
        try:
            wert, punkte = wert_lesen(wert_text, system)
        except ValueError:
            zaehler["ohne_wert"] += 1
            continue
        sammlung = noten_logik._collection(eintrag)
        gewicht = noten_logik._dezimal(sammlung.get("weighting"))
        gewicht = gewicht if gewicht is not None else (noten_logik._dezimal(eintrag.get("weighting")) or 1.0)
        datum = noten_logik._datum(eintrag.get("given_at")) or noten_logik._datum(sammlung.get("given_at"))
        art = noten_logik._text(sammlung.get("type")) or noten_logik._text(eintrag.get("type"))
        bezeichnung = (noten_logik._text(sammlung.get("name")) or noten_logik._text(eintrag.get("name"))
                       or noten_logik._text(eintrag.get("title")) or noten_logik._text(eintrag.get("comment")))
        fach = noten_logik.fach_name(eintrag)
        kennung = str(eintrag.get("id") or "").strip()
        if not kennung:     # ohne ID: Schlüssel aus dem Inhalt (bleibt gleich, solange beste.schule nichts ändert)
            kennung = "h" + hashlib.sha1(f"{fach}|{datum}|{wert_text}|{art}|{bezeichnung}".encode()).hexdigest()[:16]
        zeitraum = noten_logik._text(eintrag.get("interval")) or noten_logik._text(sammlung.get("interval"))
        treffer = _HALBJAHR_RE.search(zeitraum or "")
        halbjahr = int(treffer.group(1)) if treffer else (halbjahr_von(datum) if datum else None)
        yield Leistung(
            schluessel=f"bs:{kennung}", fach=fach, wert_text=wert_text, wert=wert, punkte=punkte, datum=datum, art=art,
            bezeichnung=bezeichnung, gewicht=float(gewicht), schuljahr=schuljahr_von(datum) if datum else "",
            halbjahr=halbjahr, quelle=QUELLE_API, version=1, erfasst_am=erfasst,
        )


# ------------------------------------------------------------------ Auswertung (ohne GUI)
@dataclass(frozen=True)
class Filter:
    schuljahr: str | None = None            # None = alle Schuljahre
    halbjahr: int | None = None             # None = beide
    art: str | None = None                  # None = alle, „ka“ = Klassenarbeiten, „so“ = alle anderen
    faecher: frozenset[str] | None = None   # None = alle Fächer sichtbar


def filtern(leistungen: Iterable[Leistung], filter_: Filter) -> list[Leistung]:
    ergebnis = []
    for l in leistungen:
        if l.ausgeblendet:
            continue
        if filter_.schuljahr and l.schuljahr != filter_.schuljahr:
            continue
        if filter_.halbjahr and l.halbjahr != filter_.halbjahr:
            continue
        ist_ka = l.art.casefold() == "ka"
        if (filter_.art == "ka" and not ist_ka) or (filter_.art == "so" and ist_ka):
            continue
        if filter_.faecher is not None and l.fach not in filter_.faecher:
            continue
        ergebnis.append(l)
    return ergebnis


Abschnitt = list[tuple[date, float]]        # (Tag, laufender Schnitt) innerhalb EINES Schuljahres


def verlauf_je_fach(leistungen: Iterable[Leistung], *, ka_so_gewichten: bool = True) -> dict[str, list[Abschnitt]]:
    """Laufender Fachschnitt nach jedem Notentag – je Schuljahr ein eigener Abschnitt (der Schnitt beginnt im neuen
    Schuljahr neu). Leistungen ohne Datum zählen hier nicht (sie haben keinen Platz auf der Zeitachse)."""
    gruppen: dict[tuple[str, str], list[Leistung]] = {}
    for l in leistungen:
        if l.datum is not None and not l.ausgeblendet:
            gruppen.setdefault((l.fach, l.schuljahr), []).append(l)
    verlauf: dict[str, list[Abschnitt]] = {}
    for (fach, _jahr), liste in sorted(gruppen.items(), key=lambda e: (e[0][0].casefold(), e[0][1])):
        liste.sort(key=lambda l: l.datum)
        abschnitt: Abschnitt = []
        for tag in sorted({l.datum for l in liste}):
            schnitt = noten_logik.fachschnitt([l.als_note() for l in liste if l.datum <= tag], ka_so_gewichten)
            if schnitt is not None:
                abschnitt.append((tag, schnitt))
        if abschnitt:
            verlauf.setdefault(fach, []).append(abschnitt)
    return verlauf


def gesamtverlauf(verlauf: dict[str, list[Abschnitt]]) -> list[Abschnitt]:
    """Gesamtschnitt (Mittel der Fachschnitte, jedes Fach gleich – wie ``noten_logik.gesamtschnitt``) an jedem Tag, an
    dem sich ein Fachschnitt ändert; je Schuljahr ein Abschnitt."""
    je_jahr: dict[str, dict[str, Abschnitt]] = {}
    for fach, abschnitte in verlauf.items():
        for abschnitt in abschnitte:
            je_jahr.setdefault(schuljahr_von(abschnitt[0][0]), {})[fach] = abschnitt
    ergebnis = []
    for jahr in sorted(je_jahr):
        faecher = je_jahr[jahr]
        abschnitt = []
        for tag in sorted({t for punkte in faecher.values() for t, _ in punkte}):
            stand = [next(w for t, w in reversed(punkte) if t <= tag) for punkte in faecher.values()
                     if punkte[0][0] <= tag]
            abschnitt.append((tag, sum(stand) / len(stand)))
        ergebnis.append(abschnitt)
    return ergebnis


def schuljahresvergleich(leistungen: Iterable[Leistung], *, ka_so_gewichten: bool = True
                         ) -> dict[str, dict[str, float]]:
    """{Schuljahr: {Fach: Schnitt, …, „Gesamt“: Mittel der Fachschnitte}} – Leistungen ohne Schuljahr zählen nicht."""
    je_jahr: dict[str, list[Leistung]] = {}
    for l in leistungen:
        if l.schuljahr and not l.ausgeblendet:
            je_jahr.setdefault(l.schuljahr, []).append(l)
    ergebnis: dict[str, dict[str, float]] = {}
    for jahr in sorted(je_jahr):
        stats = noten_logik.fach_uebersicht([l.als_note() for l in je_jahr[jahr]], ka_so_gewichten)
        if stats:
            ergebnis[jahr] = {s.fach: s.schnitt for s in stats}
            ergebnis[jahr]["Gesamt"] = noten_logik.gesamtschnitt(stats)
    return ergebnis


def schuljahre(leistungen: Iterable[Leistung]) -> list[str]:
    return sorted({l.schuljahr for l in leistungen if l.schuljahr}, reverse=True)
