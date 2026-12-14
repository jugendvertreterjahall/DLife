"""
Reine Rechenlogik für die Noten-Ansicht von beste.schule.

Kein GUI- und kein Netzwerk-Code - dadurch leicht testbar. Bekommt die
rohen Einträge von `BesteSchuleAPI.noten_abrufen()` (GET /grades) und macht
daraus:
    - saubere Note-Objekte (Fach, Wert, Gewicht, Art, Datum, Bezeichnung)
    - Fachschnitte (optional Klassenarbeiten/Sonstige gewichtet)
    - Gesamtschnitt, Trend je Fach und einen Ziel-Check

Die wichtigsten Stellschrauben stehen direkt hier oben.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional

# ----------------------------------------------------------------------
# Einstellungen
# ----------------------------------------------------------------------

# "auto" erkennt das System selbst: kommt irgendwo ein Wert > 6 vor, werden
# die Werte als Punkte (0-15) gelesen, sonst als Noten (1-6).
# Erzwingen: "noten" oder "punkte".
NOTENSYSTEM = "auto"

# Notentendenzen: 2+ = 2 - TENDENZ_WERT, 2- = 2 + TENDENZ_WERT
TENDENZEN_ZAEHLEN = True
TENDENZ_WERT = 0.3

# Anteil der Klassenarbeiten (Art "KA") am Fachschnitt, wenn es sowohl
# Klassenarbeiten als auch andere Noten ("SO", Tests, Mündlich ...) gibt.
KA_ANTEIL = 0.5

# Ziel-Check: Gesamtschnitt muss UNTER diesem Wert liegen ("1 vor dem Komma")
# und kein Fach darf unter dieser Punktzahl (gerundet) liegen.
ZIEL_SCHNITT_MAX = 2.0
ZIEL_MIN_PUNKTE = 10

# Ab dieser Differenz (in Notenpunkten) zwischen den letzten 3 Noten und den
# davor gilt ein Fach als steigend/fallend.
TREND_SCHWELLE = 0.25

ART_NAMEN = {"ka": "Klassenarbeit", "so": "Sonstige"}

_WERT_RE = re.compile(r"^\s*([+-])?\s*(\d{1,2}(?:[.,]\d+)?)\s*([+-])?\s*$")
_DEZIMAL_RE = re.compile(r"\d+(?:[.,]\d+)?")


# ----------------------------------------------------------------------
# Datenklassen
# ----------------------------------------------------------------------

@dataclass
class Note:
    fach: str
    wert_text: str          # so, wie die API den Wert liefert (z. B. "2+")
    wert: float             # Note im 1-6-System, Tendenz eingerechnet
    punkte: float           # gleicher Wert im 15-Punkte-System
    gewicht: float
    art: str                # z. B. "KA", "SO" oder ""
    bezeichnung: str
    datum: Optional[date]


@dataclass
class FachStat:
    fach: str
    schnitt: float          # Notenschnitt (1-6)
    punkte: float           # Punkteschnitt (0-15)
    anzahl: int
    trend: str              # "↑", "↓", "→" oder "–"
    noten: List[Note]


# ----------------------------------------------------------------------
# Umrechnung & Formatierung
# ----------------------------------------------------------------------

def punkte_aus_note(note: float) -> float:
    """1,0 -> 14 Punkte, 2,0 -> 11, 2,33 -> 10 (lineare Standard-Umrechnung)."""
    return 17 - 3 * note


def punkte_gerundet(punkte: float) -> int:
    return int(min(15.0, max(0.0, punkte)) + 0.5)


def note_text(wert: Optional[float]) -> str:
    if wert is None:
        return "-"
    return f"{min(6.0, max(1.0, wert)):.2f}".replace(".", ",")


def punkte_text(punkte: Optional[float]) -> str:
    if punkte is None:
        return "-"
    return f"{min(15.0, max(0.0, punkte)):.1f}".replace(".", ",")


def datum_text(wert: Optional[date]) -> str:
    return wert.strftime("%d.%m.%Y") if wert else "-"


def gewicht_text(gewicht: float) -> str:
    return f"{gewicht:g}".replace(".", ",")


def art_text(art: str) -> str:
    if not art:
        return "-"
    return ART_NAMEN.get(art.casefold(), art)


# ----------------------------------------------------------------------
# Rohdaten lesen (defensiv - die API-Felder sind nur teilweise dokumentiert)
# ----------------------------------------------------------------------

def _flach(eintrag: dict) -> dict:
    """Legt evtl. unter "attributes" verschachtelte Felder auf die oberste Ebene."""
    attrs = eintrag.get("attributes")
    if isinstance(attrs, dict):
        return {**attrs, **eintrag}
    return eintrag


def _text(objekt) -> str:
    if isinstance(objekt, str):
        return objekt.strip()
    if isinstance(objekt, dict):
        for schluessel in ("name", "short_name", "shortName", "title", "local_id", "value"):
            gefunden = _text(objekt.get(schluessel))
            if gefunden:
                return gefunden
        attrs = objekt.get("attributes")
        if isinstance(attrs, dict):
            return _text(attrs)
    return ""


def _dezimal(wert) -> Optional[float]:
    if isinstance(wert, bool):
        return None
    if isinstance(wert, (int, float)):
        return float(wert)
    if isinstance(wert, str):
        treffer = _DEZIMAL_RE.search(wert)
        if treffer:
            return float(treffer.group(0).replace(",", "."))
    return None


def _zahl_und_tendenz(wert):
    """-> (zahl, tendenz) mit tendenz +1 (z. B. "2+"), -1 ("2-") oder 0; sonst None."""
    if isinstance(wert, bool):
        return None
    if isinstance(wert, (int, float)):
        return float(wert), 0
    if isinstance(wert, dict):
        for schluessel in ("value", "grade", "name"):
            ergebnis = _zahl_und_tendenz(wert.get(schluessel))
            if ergebnis is not None:
                return ergebnis
        return None
    if not isinstance(wert, str):
        return None

    text = wert.strip().replace("\u2212", "-").replace("\u2013", "-")
    treffer = _WERT_RE.match(text)
    if not treffer:
        return None

    zahl = float(treffer.group(2).replace(",", "."))
    vorzeichen = treffer.group(1) or treffer.group(3)
    tendenz = {"+": 1, "-": -1}.get(vorzeichen, 0)
    return zahl, tendenz


def _datum(wert) -> Optional[date]:
    if isinstance(wert, str) and len(wert) >= 10:
        try:
            return date.fromisoformat(wert[:10])
        except ValueError:
            return None
    return None


def _collection(eintrag: dict) -> dict:
    sammlung = eintrag.get("collection")
    return _flach(sammlung) if isinstance(sammlung, dict) else {}


def fach_name(eintrag: dict) -> str:
    """Fachname aus einer Note oder Endnote (Objekt, Text oder Sammlung)."""
    eintrag = _flach(eintrag)
    sammlung = _collection(eintrag)
    for kandidat in (
        eintrag.get("subject"), eintrag.get("subject_name"),
        sammlung.get("subject"), sammlung.get("subject_name"),
    ):
        text = _text(kandidat)
        if text:
            return text
    return "Ohne Fach"


def parse_noten(rohdaten, system: str = None) -> List[Note]:
    """Rohe /grades-Einträge -> Liste von Note-Objekten, neueste zuerst.
    Einträge ohne lesbaren Wert (z. B. "entschuldigt") werden übersprungen."""
    system = system or NOTENSYSTEM
    eintraege = [_flach(e) for e in (rohdaten or []) if isinstance(e, dict)]
    paare = [(e, _zahl_und_tendenz(e.get("value"))) for e in eintraege]

    if system == "auto":
        system = "punkte" if any(p and p[0] > 6 for _e, p in paare) else "noten"

    noten: List[Note] = []
    for eintrag, paar in paare:
        if paar is None:
            continue
        zahl, tendenz = paar

        if system == "punkte":
            if not 0 <= zahl <= 15:
                continue
            punkte = zahl
            wert = (17 - punkte) / 3
        else:
            if not 1 <= zahl <= 6:
                continue
            wert = zahl - (tendenz * TENDENZ_WERT if TENDENZEN_ZAEHLEN else 0)
            wert = min(6.0, max(1.0, wert))
            punkte = punkte_aus_note(wert)

        sammlung = _collection(eintrag)
        gewicht = _dezimal(sammlung.get("weighting"))
        if gewicht is None:
            gewicht = _dezimal(eintrag.get("weighting"))
        if gewicht is None:
            gewicht = 1.0

        noten.append(Note(
            fach=fach_name(eintrag),
            wert_text=_text(eintrag.get("value")) or str(eintrag.get("value")),
            wert=wert,
            punkte=punkte,
            gewicht=gewicht,
            art=_text(sammlung.get("type")) or _text(eintrag.get("type")),
            bezeichnung=(_text(sammlung.get("name")) or _text(eintrag.get("name"))
                         or _text(eintrag.get("title")) or _text(eintrag.get("comment"))),
            datum=_datum(eintrag.get("given_at")) or _datum(sammlung.get("given_at")),
        ))

    noten.sort(key=lambda n: (n.datum is None, -n.datum.toordinal() if n.datum else 0))
    return noten


# ----------------------------------------------------------------------
# Schnitte, Trend, Ziel-Check
# ----------------------------------------------------------------------

def _mittelwert(noten: List[Note]) -> Optional[float]:
    zaehlende = [n for n in noten if n.gewicht > 0]
    gesamtgewicht = sum(n.gewicht for n in zaehlende)
    if not gesamtgewicht:
        return None
    return sum(n.wert * n.gewicht for n in zaehlende) / gesamtgewicht


def fachschnitt(noten: List[Note], ka_so_gewichten: bool = True) -> Optional[float]:
    """Gewichteter Schnitt eines Fachs (Gewicht = Gewichtung der Notensammlung).
    Mit ka_so_gewichten zählen Klassenarbeiten zu KA_ANTEIL, alle anderen
    Noten zum Rest - sofern es beide Gruppen gibt."""
    zaehlende = [n for n in noten if n.gewicht > 0]
    if not zaehlende:
        return None

    if ka_so_gewichten:
        klassenarbeiten = [n for n in zaehlende if n.art.casefold() == "ka"]
        sonstige = [n for n in zaehlende if n.art.casefold() != "ka"]
        if klassenarbeiten and sonstige:
            return (KA_ANTEIL * _mittelwert(klassenarbeiten)
                    + (1 - KA_ANTEIL) * _mittelwert(sonstige))

    return _mittelwert(zaehlende)


def _trend(noten: List[Note]) -> str:
    datiert = sorted((n for n in noten if n.datum and n.gewicht > 0), key=lambda n: n.datum)
    if len(datiert) < 4:
        return "–"
    besser_um = _mittelwert(datiert[:-3]) - _mittelwert(datiert[-3:])
    if besser_um > TREND_SCHWELLE:
        return "↑"
    if besser_um < -TREND_SCHWELLE:
        return "↓"
    return "→"


def fach_uebersicht(noten: List[Note], ka_so_gewichten: bool = True) -> List[FachStat]:
    nach_fach: Dict[str, List[Note]] = {}
    for note in noten:
        nach_fach.setdefault(note.fach, []).append(note)

    uebersicht = []
    for fach in sorted(nach_fach, key=str.casefold):
        schnitt = fachschnitt(nach_fach[fach], ka_so_gewichten)
        if schnitt is None:
            continue
        uebersicht.append(FachStat(
            fach=fach,
            schnitt=schnitt,
            punkte=punkte_aus_note(schnitt),
            anzahl=len(nach_fach[fach]),
            trend=_trend(nach_fach[fach]),
            noten=nach_fach[fach],
        ))
    return uebersicht


def gesamtschnitt(faecher: List[FachStat]) -> Optional[float]:
    """Mittel der Fachschnitte (jedes Fach zählt gleich)."""
    if not faecher:
        return None
    return sum(f.schnitt for f in faecher) / len(faecher)


def ziel_check(faecher: List[FachStat], gesamt: Optional[float]) -> Optional[dict]:
    if gesamt is None:
        return None
    unter = [f for f in faecher if punkte_gerundet(f.punkte) < ZIEL_MIN_PUNKTE]
    schnitt_ok = round(gesamt, 2) < ZIEL_SCHNITT_MAX
    return {"schnitt_ok": schnitt_ok, "faecher_unter": unter,
            "erreicht": schnitt_ok and not unter}


def faecher_namen(noten: List[Note]) -> List[str]:
    return sorted({n.fach for n in noten}, key=str.casefold)


def neueste_endnoten(endnoten_roh) -> Dict[str, str]:
    """Fach -> Endnote (Text) aus /finalgrades. Die API-Liste ist bereits
    neueste zuerst sortiert, der erste Treffer je Fach gewinnt."""
    ergebnis: Dict[str, str] = {}
    for eintrag in endnoten_roh or []:
        if not isinstance(eintrag, dict):
            continue
        eintrag = _flach(eintrag)
        text = _text(eintrag.get("value"))
        if not text:
            continue
        ergebnis.setdefault(fach_name(eintrag), text)
    return ergebnis