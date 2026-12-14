"""Tages- und Zeitraumangaben aus der Anfrage des Nutzers (E26 Paket 1b, 08.12.2026).

Live 08.12. (Paket-1-Serie, llama3.2): „Welche Termine habe ich morgen?“ – das Modell fragte den HEUTIGEN Tag ab, und
DLive zeigte die (leere) Übersicht von heute als Erfolg. Kleine Modelle rechnen Kalenderdaten unzuverlässig um. Deshalb
gilt wie schon bei ``create_calendar_event``: Nennt der Nutzer einen Tag oder Zeitraum, entscheidet SEINE Angabe, nicht
das Datum, das ein Modell daraus gemacht hat.

Erkannt werden nur eindeutige Angaben: ISO-Datum, TT.MM.(JJJJ), gestern/heute/morgen/übermorgen, Wochentage (auch
„kommenden …“, „diesen …“, „nächste Woche …“), „diese/nächste Woche“, „(am) Wochenende“, „in den nächsten N Tagen“,
„bis <Tag>“ und „von <Tag> bis <Tag>“. Stehen mehrere verschiedene Angaben im Satz, entscheidet diese Hilfe nichts
(``None``) – dann gilt wie bisher die Angabe des Modells.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

_WOCHENTAGE = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_WT = "(" + "|".join(_WOCHENTAGE) + ")"
_NAECHSTE = r"(?:n(?:ä|ae)chste[nrs]?|kommende[nrs]?)"
_ZAHLWOERTER = {"zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "fuenf": 5, "sechs": 6, "sieben": 7, "acht": 8,
                "neun": 9, "zehn": 10, "vierzehn": 14}
_ANZAHL = r"(\d{1,2}|" + "|".join(_ZAHLWOERTER) + ")"


@dataclass(frozen=True, slots=True)
class Angabe:
    """Eine erkannte Angabe: Position im (kleingeschriebenen) Text und der Zeitraum, den sie meint."""
    start: int
    ende: int
    von: date
    bis: date

    @property
    def ein_tag(self) -> bool:
        return self.von == self.bis


def _naechster(wochentag: int, heute: date) -> date:
    """Nächster solcher Wochentag NACH heute („Freitag“ am Freitag = in einer Woche) – wie die vorhandenen Werkzeuge."""
    return heute + timedelta(days=(wochentag - heute.weekday()) % 7 or 7)


def _ohne_jahr(tag: int, monat: int, heute: date) -> date | None:
    """TT.MM. ohne Jahr: dieses Jahr – liegt das mehr als ein halbes Jahr zurück, das nächste („05.01.“ im Dezember)."""
    try:
        kandidat = date(heute.year, monat, tag)
    except ValueError:
        return None
    if (heute - kandidat).days > 180:
        try:
            return date(heute.year + 1, monat, tag)
        except ValueError:
            return None
    return kandidat


def _anzahl(wert: str) -> int:
    return int(wert) if wert.isdigit() else _ZAHLWOERTER[wert]


def angaben(text: str | None, heute: date) -> list[Angabe]:
    """Alle erkannten Angaben in Textreihenfolge; spezifischere Muster haben Vorrang, Überlappungen zählen einmal."""
    t = (text or "").lower()
    montag = heute - timedelta(days=heute.weekday())
    sonntag = montag + timedelta(days=6)

    def wochenende(naechstes: bool) -> tuple[date, date]:
        if heute.weekday() >= 5 and not naechstes:
            return heute, sonntag
        samstag = montag + timedelta(days=5) + (timedelta(days=7) if heute.weekday() >= 5 else timedelta())
        return samstag, samstag + timedelta(days=1)

    muster: list[tuple[str, object]] = [
        (r"\b(\d{4})-(\d{2})-(\d{2})\b", lambda m: date(int(m[1]), int(m[2]), int(m[3]))),
        (r"\b(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})\b", lambda m: date(int(m[3]), int(m[2]), int(m[1]))),
        (r"\b(\d{1,2})\.\s?(\d{1,2})\.(?!\s?\d)", lambda m: _ohne_jahr(int(m[1]), int(m[2]), heute)),
        (r"\b(?:übermorgen|uebermorgen)\b", lambda m: heute + timedelta(days=2)),
        (r"\bvorgestern\b", lambda m: heute - timedelta(days=2)),
        (r"\bgestern\b", lambda m: heute - timedelta(days=1)),
        (r"\bmorgen\b", lambda m: heute + timedelta(days=1)),
        (r"\bheute\b", lambda m: heute),
        (rf"\b{_NAECHSTE}\s+woche\s+{_WT}\b",
         lambda m: montag + timedelta(days=7 + _WOCHENTAGE.index(m[1]))),
        (rf"\b{_NAECHSTE}\s+{_WT}\b", lambda m: _naechster(_WOCHENTAGE.index(m[1]), heute)),
        (rf"\bdiese[nmrs]?\s+{_WT}\b",
         lambda m: heute + timedelta(days=(_WOCHENTAGE.index(m[1]) - heute.weekday()) % 7)),
        (rf"\b{_NAECHSTE}\s+wochenende\b", lambda m: wochenende(True)),
        (r"\b(?:am\s+|dieses\s+|übers\s+|ueber(?:s|\s+das)\s+)?wochenende\b", lambda m: wochenende(False)),
        (rf"\b{_NAECHSTE}\s+woche\b", lambda m: (montag + timedelta(days=7), sonntag + timedelta(days=7))),
        (r"\bdiese[rn]?\s+woche\b", lambda m: (heute, sonntag)),
        (rf"\bin\s+den\s+n(?:ä|ae)chsten\s+{_ANZAHL}\s+tagen\b",
         lambda m: (heute, heute + timedelta(days=_anzahl(m[1])))),
        (rf"\b{_NAECHSTE}\s+{_ANZAHL}\s+tage[n]?\b", lambda m: (heute, heute + timedelta(days=_anzahl(m[1])))),
        (rf"\b{_WT}\b", lambda m: _naechster(_WOCHENTAGE.index(m[1]), heute)),
    ]
    gefunden: list[Angabe] = []
    belegt: list[tuple[int, int]] = []
    for regex, wert in muster:
        for treffer in re.finditer(regex, t):
            if any(treffer.start() < b and a < treffer.end() for a, b in belegt):
                continue
            try:
                ergebnis = wert(treffer)
            except (ValueError, KeyError):
                ergebnis = None
            if ergebnis is None:
                continue
            von, bis = ergebnis if isinstance(ergebnis, tuple) else (ergebnis, ergebnis)
            gefunden.append(Angabe(treffer.start(), treffer.end(), von, bis))
            belegt.append((treffer.start(), treffer.end()))
    return sorted(gefunden, key=lambda a: a.start)


def zeitraum(text: str | None, heute: date) -> tuple[date, date] | None:
    """Der EINE Zeitraum, nach dem der Nutzer fragt – oder ``None`` (keine oder widersprüchliche Angaben).

    „morgen“ → (morgen, morgen) · „diese Woche“ → (heute, Sonntag) · „bis Freitag“ → (heute, Freitag) ·
    „von Montag bis Mittwoch“ → (Montag, Mittwoch)."""
    t = (text or "").lower()
    liste = angaben(t, heute)
    if len(liste) == 2 and re.fullmatch(r"\s*(?:bis|-|–)\s*(?:zum\s+|einschließlich\s+|einschliesslich\s+)?",
                                        t[liste[0].ende:liste[1].start]):
        von, bis = liste[0].von, liste[1].bis
        if bis < von and (von - bis).days < 7:        # „von Montag bis Mittwoch“ an einem Dienstag: Mittwoch danach
            bis += timedelta(days=7)
        return (von, bis) if von <= bis else None
    if not liste or len({(a.von, a.bis) for a in liste}) != 1:
        return None
    angabe = liste[0]
    if re.search(r"\bbis\s+(?:zum\s+|einschließlich\s+|einschliesslich\s+)?(?:am\s+|den\s+)?$", t[:angabe.start]):
        return (min(heute, angabe.von), angabe.bis)
    return angabe.von, angabe.bis


def zieldatum(text: str | None, heute: date) -> date | None:
    """Zieltag einer Verschiebung: die Tagesangabe nach „auf/nach/zum/für“ („… von Montag auf Freitag“ → Freitag),
    sonst die einzige Tagesangabe im Satz; Zeiträume („nächste Woche“) und mehrdeutige Sätze → ``None``."""
    t = (text or "").lower()
    tage = [a for a in angaben(t, heute) if a.ein_tag]
    nach_praeposition = [a for a in tage if re.search(r"\b(?:auf|nach|zum|zu|für|fuer)\s+(?:den\s+|die\s+|das\s+)?$",
                                                      t[:a.start])]
    if len({a.von for a in nach_praeposition}) == 1:
        return nach_praeposition[0].von
    if len({a.von for a in tage}) == 1 and not nach_praeposition:
        return tage[0].von
    return None


def ohne_angaben(text: str | None, heute: date) -> str:
    """Text ohne die erkannten Tagesangaben – damit „auf Freitag“ nicht als Teil eines Eintragstitels zählt."""
    t = (text or "").lower()
    for angabe in reversed(angaben(t, heute)):
        t = t[:angabe.start] + " " + t[angabe.ende:]
    return t


def ohne_angaben_im_text(text: str | None, heute: date) -> str:
    """Wie ``ohne_angaben``, aber in der Schreibweise des Originals (für Titel wie „Anruf bei Oma“). Die Positionen der
    Angaben gelten, weil ``lower()`` die Länge erhält; ändert sich die Länge doch einmal, kleingeschrieben."""
    original = text or ""
    if len(original.lower()) != len(original):
        return " ".join(ohne_angaben(original, heute).split())
    for angabe in reversed(angaben(original, heute)):
        original = original[:angabe.start] + " " + original[angabe.ende:]
    return " ".join(original.split())
