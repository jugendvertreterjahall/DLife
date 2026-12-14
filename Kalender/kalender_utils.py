"""Reine Hilfsfunktionen für den Kalender: sichere Dateinamen, Datumsraster,
Berechnung wiederkehrender Termine. Keine GUI-Abhängigkeiten, dadurch
einzeln und zuverlässig testbar."""

from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo

UNGUELTIGE_DATEIZEICHEN = r'\/:*?"<>|'

KATEGORIE_FARBEN = {
    "Lernen": "#4CAF50",
    "Termine": "#3B82F6",
    "Training": "#F97316",
    "Hobby": "#A855F7",
    "Wichtig": "#EF4444",
    "Schule": "#F59E0B",
    "Arbeit": "#06B6D4",
    "Privat": "#EC4899",
    "Sonstiges": "#9CA3AF",
}
STANDARD_FARBE = "#9CA3AF"
WOCHENTAGE_KURZ = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
WOCHENTAGE_LANG = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_BERLIN = ZoneInfo("Europe/Berlin")


def berlin_now() -> datetime:
    return datetime.now(_BERLIN)


def berlin_heute() -> date:
    return berlin_now().date()


def datum_aus_natuerlicher_angabe(
    text: str,
    heute: date | None = None,
    *,
    allow_bare_weekday: bool = False,
) -> date | None:
    if not isinstance(text, str):
        return None
    normalized = " ".join(text.casefold().split())
    referenz = heute or berlin_heute()

    for match in re.finditer(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4})\b", normalized):
        parsed = _parse_explicit_date(match.group(0))
        if parsed is not None:
            return parsed

    if re.search(r"\b(?:übermorgen|uebermorgen)\b", normalized):
        return referenz + timedelta(days=2)
    if re.search(r"\bmorgen\b", normalized):
        return referenz + timedelta(days=1)
    if re.search(r"\bheute\b", normalized):
        return referenz

    naechste_woche = re.search(
        r"\b(?:n(?:ä|ae)chst(?:e[nr]?)|kommend(?:e[nr]?))\s+woche\s+"
        r"(montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b",
        normalized,
    )
    if naechste_woche:
        naechster_montag = referenz + timedelta(days=7 - referenz.weekday())
        return naechster_montag + timedelta(days=WOCHENTAGE_LANG.index(naechste_woche.group(1)))

    resolved = naechstes_datum_fuer_wochentag(normalized, heute=referenz)
    if resolved is not None:
        return resolved
    if allow_bare_weekday:
        bare_weekday = re.fullmatch(r"(?:am\s+)?(montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)", normalized)
        if bare_weekday:
            weekday = WOCHENTAGE_LANG.index(bare_weekday.group(1))
            distance = (weekday - referenz.weekday()) % 7 or 7
            return referenz + timedelta(days=distance)
    return None


def naechstes_datum_fuer_wochentag(text: str, heute: date | None = None) -> date | None:
    """Resolve explicit German 'kommenden/nächsten <weekday>' requests deterministically."""
    match = re.search(
        r"\b(?:kommend(?:e[nr]?)?|n(?:ä|ae)chst(?:e[nr]?)?)\s+"
        r"(montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b",
        text.casefold(),
    )
    if not match:
        return None
    referenz = heute or berlin_heute()
    wochentag = WOCHENTAGE_LANG.index(match.group(1))
    abstand = (wochentag - referenz.weekday()) % 7 or 7
    return referenz + timedelta(days=abstand)


def ausdruecklich_genanntes_datum(text: str, erwartet: date) -> bool:
    if not isinstance(text, str):
        return False
    for match in re.finditer(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4})\b", text):
        if _parse_explicit_date(match.group(0)) == erwartet:
            return True
    return False


def _parse_explicit_date(value: str) -> date | None:
    if "-" in value and value[:4].isdigit():
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def wochentag_fuer_datum(value: date) -> str:
    return WOCHENTAGE_LANG[value.weekday()].capitalize()


def kalender_dateiname_sicher(text: str) -> str:
    """Wandelt einen beliebigen Titel in einen dateisystem-sicheren Namen um."""
    name = (text or "").strip() or "Ohne Titel"
    for zeichen in UNGUELTIGE_DATEIZEICHEN:
        name = name.replace(zeichen, "_")
    return name


def datum_parsen(text: str):
    """Gibt ein date-Objekt zurück, oder None bei leerem/ungültigem Text -
    wirft NIE eine Exception (wichtig für robuste Fehlerbehandlung bei
    beschädigten/fehlenden JSON-Feldern)."""
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def ist_gueltiges_datum(text: str) -> bool:
    return datum_parsen(text) is not None


def ist_gueltige_uhrzeit(text: str) -> bool:
    if not text:
        return True  # Uhrzeit ist optional
    try:
        datetime.strptime(text, "%H:%M")
        return True
    except (ValueError, TypeError):
        return False


def monatsraster(jahr: int, monat: int) -> list:
    """
    Gibt eine Liste von 6 Wochen zurück, jede Woche eine Liste von 7
    date-Objekten (Montag-Sonntag). Tage außerhalb des Monats sind trotzdem
    echte date-Objekte - der Aufrufer entscheidet per Vergleich mit `monat`,
    ob er sie abgedunkelt darstellt. Immer exakt 6 Wochen, damit das
    Rasterlayout nie springt.
    """
    erster_tag = date(jahr, monat, 1)
    start_versatz = erster_tag.weekday()  # 0 = Montag
    raster_start = erster_tag - timedelta(days=start_versatz)

    wochen = []
    aktueller_tag = raster_start
    for _ in range(6):
        woche = [aktueller_tag + timedelta(days=i) for i in range(7)]
        wochen.append(woche)
        aktueller_tag += timedelta(days=7)
    return wochen


def naechster_monat(jahr: int, monat: int):
    if monat == 12:
        return jahr + 1, 1
    return jahr, monat + 1


def vorheriger_monat(jahr: int, monat: int):
    if monat == 1:
        return jahr - 1, 12
    return jahr, monat - 1


def wochenstart(datum_obj: date) -> date:
    """Montag der Woche, in der datum_obj liegt."""
    return datum_obj - timedelta(days=datum_obj.weekday())


def event_vorkommen(event: dict, von: date, bis: date) -> list:
    """
    Berechnet alle Vorkommen (als date-Objekte, aufsteigend sortiert) eines
    Events im Zeitraum [von, bis] (inklusiv), unter Berücksichtigung von
    event["wiederholung"]. Ein Event ohne Wiederholung (oder typ=="keine")
    kommt höchstens einmal vor. Ungültige/fehlende Datumsangaben führen zu
    einer leeren Liste statt einem Crash.
    """
    basis_datum = datum_parsen(event.get("datum", ""))
    if basis_datum is None or bis < von:
        return []

    wiederholung = event.get("wiederholung") or {"typ": "keine"}
    typ = wiederholung.get("typ", "keine")

    if typ == "keine":
        if von <= basis_datum <= bis:
            return [basis_datum]
        return []

    enddatum = datum_parsen(wiederholung.get("enddatum") or "") or date(2100, 1, 1)
    grenze = min(bis, enddatum)
    if grenze < basis_datum:
        return []

    vorkommen = []

    if typ == "taeglich":
        tag = max(von, basis_datum)
        while tag <= grenze:
            vorkommen.append(tag)
            tag += timedelta(days=1)

    elif typ == "woechentlich":
        ziel_wochentage = set(wiederholung.get("wochentage") or [basis_datum.weekday()])
        tag = max(von, basis_datum)
        while tag <= grenze:
            if tag.weekday() in ziel_wochentage:
                vorkommen.append(tag)
            tag += timedelta(days=1)

    elif typ == "monatlich":
        ziel_tag_im_monat = basis_datum.day
        start_datum = max(von, basis_datum)
        pruef_jahr, pruef_monat = start_datum.year, start_datum.month
        while date(pruef_jahr, pruef_monat, 1) <= grenze:
            try:
                kandidat = date(pruef_jahr, pruef_monat, ziel_tag_im_monat)
            except ValueError:
                kandidat = None  # z.B. 31. Februar existiert nicht - Monat wird übersprungen
            if kandidat and basis_datum <= kandidat <= grenze and von <= kandidat:
                vorkommen.append(kandidat)
            pruef_jahr, pruef_monat = naechster_monat(pruef_jahr, pruef_monat)

    elif typ == "jaehrlich":
        start_jahr = max(von.year, basis_datum.year)
        jahr = start_jahr
        while date(jahr, 1, 1) <= grenze:
            try:
                kandidat = date(jahr, basis_datum.month, basis_datum.day)
            except ValueError:
                kandidat = None  # 29. Februar in einem Nicht-Schaltjahr
            if kandidat and basis_datum <= kandidat <= grenze and von <= kandidat:
                vorkommen.append(kandidat)
            jahr += 1

    return sorted(vorkommen)