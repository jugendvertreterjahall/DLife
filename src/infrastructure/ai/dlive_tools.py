from pathlib import Path
from datetime import date, datetime, timedelta
import re
from typing import List, Dict, Any, Optional
from zipfile import BadZipFile
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile
from src.application.services.todo_service import ToDoService, ToDoDTO
from src.application.services.note_service import NoteService, NoteDTO
from src.application.services.learning_plan_service import LearningPlanService
from src.application.services.suche import id_aus_angabe, suchwoerter, trefferzeile, wortweise_suchen
from src.infrastructure.ai import anfragedatum
from src.infrastructure.ai import dlive_absicht as absicht
from src.infrastructure.ai.aufgaben_klassifikation import notizabsicht
from src.infrastructure.ai.tool_validation import ToolArgumentError, argumente_pruefen
from config.settings import AKTIVE_TODOS, HOBBY_ORDNER, KALENDER_ORDNER, LERNPLAN_ORDNER
from Kalender.kalender_manager import KalenderManager
from Kalender.kalender_utils import (
    KATEGORIE_FARBEN,
    ausdruecklich_genanntes_datum,
    berlin_heute,
    berlin_now,
    datum_aus_natuerlicher_angabe,
    ist_gueltige_uhrzeit,
    wochentag_fuer_datum,
)

_VORGEGEBENE_TODO_TITEL = (
    "Einkäufe erledigen", "Unterlagen sortieren", "E-Mail beantworten", "Termin vorbereiten",
    "Zimmer aufräumen", "Wäsche waschen", "Pflanzen gießen", "Rechnung prüfen",
    "Arbeitsplatz ordnen", "Paket versenden", "Mahlzeit vorbereiten", "Wochenplan erstellen",
    "Dateien sichern", "Freund anrufen", "Sport machen", "Buch lesen", "Vorräte prüfen",
    "Schlüssel nachmachen", "Medikamente abholen", "Schreibtisch aufräumen",
)


_TREFFER_ANZEIGE = 20      # höchstens so viele vollständige Treffer im Suchergebnis; der Rest wird nur gezählt


def _einzeilig(text: Any, laenge: int = 120) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= laenge else text[: laenge - 1].rstrip() + "…"


_UEBERSICHT_HOECHSTENS = 50      # so viele Einträge zeigen Übersichten höchstens; der Rest wird gezählt


def _datum_angabe(wert: Any, feld: str) -> date:
    """Datum aus ISO-Angabe (YYYY-MM-DD) oder natürlicher Sprache („heute“, „morgen“, „Freitag“, „12.12.“)."""
    text = str(wert or "").strip()
    try:
        return date.fromisoformat(text)
    except ValueError:
        tag = datum_aus_natuerlicher_angabe(text, heute=berlin_heute(), allow_bare_weekday=True) if text else None
        if tag is None:
            raise ValueError(f"{feld} must be a date (YYYY-MM-DD) or a word like heute, morgen or Freitag")
        return tag


def _datum_de(iso: str) -> str:
    try:
        tag = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso or ""
    return f"{wochentag_fuer_datum(tag)}, {tag.strftime('%d.%m.%Y')}"


def _ohne_symbol(titel: Any) -> str:
    """Kalendertitel abgeleiteter Einträge tragen ein Symbol vorn (z. B. „✅ “ für ToDos) – für Text weglassen."""
    return re.sub(r"^[^\w„\"(]+", "", str(titel or "")).strip() or "Ohne Titel"


def _todo_uebersicht_text(eintraege: list[dict[str, Any]], status: str, bis: date | None) -> str:
    kopf = {"aktiv": "Offene ToDos", "erledigt": "Erledigte ToDos", "alle": "Alle ToDos"}[status]
    if bis is not None:
        kopf += f" fällig bis {bis.strftime('%d.%m.%Y')}"
    if not eintraege:
        return f"{kopf}: keine."
    zeilen = [f"{kopf} ({len(eintraege)}):"]
    for e in eintraege[:_UEBERSICHT_HOECHSTENS]:
        teile = [e["titel"] or "(ohne Titel)"]
        if e.get("datum"):
            teile.append("fällig " + _datum_de(e["datum"]) + (f" {e['uhrzeit']}" if e.get("uhrzeit") else ""))
        if e.get("prioritaet") and e["prioritaet"].casefold() not in {"mittel", "normal"}:   # „Mittel“ = Vorgabe
            teile.append(f"Priorität {e['prioritaet']}")
        if status == "alle":
            teile.append(e["status"])
        zeilen.append("- " + " – ".join(teile))
    if len(eintraege) > _UEBERSICHT_HOECHSTENS:
        zeilen.append(f"… und {len(eintraege) - _UEBERSICHT_HOECHSTENS} weitere.")
    return "\n".join(zeilen)


_PRIORITAETEN = {
    "": "", "keine": "", "none": "",
    "niedrig": "Niedrig", "low": "Niedrig", "mittel": "Mittel", "normal": "Mittel", "medium": "Mittel",
    "hoch": "Hoch", "high": "Hoch", "wichtig": "Hoch", "dringend": "Hoch",
}


def _aenderung_text(titel: str, aenderungen: dict[str, Any]) -> str:
    """Bestätigung für update_todo aus den GEPRÜFTEN Änderungen (kein Modelltext)."""
    teile = []
    for feld, wert in aenderungen.items():
        if feld == "titel":
            teile.append(f"neuer Titel „{wert}“")
        elif feld == "datum":
            teile.append("fällig " + _datum_de(wert) if wert else "Fälligkeitsdatum entfernt")
        elif feld == "uhrzeit":
            teile.append(f"Uhrzeit {wert}" if wert else "Uhrzeit entfernt")
        elif feld == "prioritaet":
            teile.append(f"Priorität {wert}" if wert else "Priorität entfernt")
        elif feld == "kategorie":
            teile.append(f"Kategorie {wert}" if wert else "Kategorie entfernt")
        elif feld == "beschreibung":
            teile.append("Beschreibung geändert" if wert else "Beschreibung entfernt")
    return f"ToDo „{titel}“ geändert: " + ", ".join(teile) + "."


# ------------------------------------------------------------------ E26 Paket 1b: Schreiben nur, was der Nutzer verlangt
# Live 08.12. (Paket-1-Serie, llama3.2): Für „Verschiebe das ToDo Chemie auf Freitag“ (gibt es nicht) änderte das Modell
# das ToDo „Bio lernen“ und leerte Datum, Priorität und Kategorie – es übergab ALLE Felder, die meisten als "". Bei
# „Verschiebe das ToDo Einkaufen auf Freitag“ entfernte es so das Datum, statt es zu setzen. Deshalb gilt für
# Schreibwerkzeuge, sobald die Anfrage des Nutzers bekannt ist (``user_request``):
# 1. Geändert wird nur ein Eintrag, den die Anfrage benennt (ein Titelwort oder die ID).
# 2. Geändert werden nur Felder, auf die sich die Anfrage bezieht; ein leerer Wert entfernt nur, wenn das Entfernen
#    dieses Feldes ausdrücklich verlangt ist; ein genannter Zieltag („auf Freitag“) gilt statt des Modelldatums.
# Ohne bekannte Anfrage (direkte Aufrufe, ältere Tests) bleibt alles wie bisher.
_AKTIONSWORT = re.compile(
    r"(?:verschieb|verleg|änder|aender|setz|stell|benenn|umbenenn|hak|abhak|markier|erledig|füg|fueg|hinzu|ergänz"
    r"|ergaenz|häng|haeng|lösch|loesch|entfern|priorisier|mach)\w*"
    r"|ab|an|termin|termine|kalender\w*|eintrag\w*|titel|datum|uhrzeit|uhr|priorität|prioritaet|kategorie|beschreibung"
    r"|fällig\w*|faellig\w*|erledigt|fertig|done|neue[nrs]?"
)
_FELDWORT = {
    "titel": r"umbenenn\w*|benenn\w*|titel\w*|name\w*|nenn\w*|heißen|heissen|heißt|heisst",
    "beschreibung": r"beschreib\w*|details?|füg\w*|fueg\w*|ergänz\w*|ergaenz\w*|hinzu\w*",
    "datum": r"verschieb\w*|verleg\w*|datum\w*|fällig\w*|faellig\w*|frist\w*|deadline",
    "uhrzeit": r"uhr|uhrzeit\w*|\d{1,2}:\d{2}|zeit|stunde\w*|minute\w*|beginn\w*|start\w*",
    "startzeit": r"uhr|uhrzeit\w*|\d{1,2}:\d{2}|zeit|stunde\w*|minute\w*|beginn\w*|start\w*",
    "endzeit": r"ende\w*|endzeit\w*|endet|bis\s+\d{1,2}(?::\d{2})?(?:\s+uhr)?",
    "prioritaet": r"priorit\w*|prio\w*|wichtig\w*|dringend\w*",
    "kategorie": r"kategori\w*",
    "ort": r"ort\w*|raum|adresse|location",
}
_ENTFERNEN = r"(?:entfern\w*|lösch\w*|loesch\w*|ohne|kein\w*|streich\w*)"


def _wort_passt(titelwort: str, anfragewort: str) -> bool:
    """Gleiches Wort oder gleicher Wortanfang (Beugung: „Einkaufs-ToDo“ ↔ „Einkaufen“, „Mathe“ ↔ „Mathematik“)."""
    if titelwort == anfragewort:
        return True
    kurz, lang = sorted((titelwort, anfragewort), key=len)
    gemeinsam = 0
    for a, b in zip(titelwort, anfragewort):
        if a != b:
            break
        gemeinsam += 1
    return (len(kurz) >= 4 and lang.startswith(kurz)) or gemeinsam >= 5


def _ziel_genannt(titel: Any, kennung: Any, anfrage: str) -> bool:
    """Benennt die Anfrage diesen Eintrag – per ID, mit dem ganzen Titel oder einem Titelwort? Tagesangaben der Anfrage
    („auf Freitag“) und Aktionswörter zählen dabei nicht als Titelwörter."""
    roh = " ".join(str(anfrage or "").casefold().split())
    ganz = " ".join(str(titel or "").casefold().split())
    if (kennung and str(kennung).casefold() in roh) or (ganz and ganz in roh):
        return True
    titelwoerter = suchwoerter(str(titel or ""))
    anfragewoerter = [w for w in suchwoerter(anfragedatum.ohne_angaben(roh, berlin_heute()))
                      if not _AKTIONSWORT.fullmatch(w)]
    return any(_wort_passt(t, a) for t in titelwoerter for a in anfragewoerter)


def _ziel_pruefen(art: str, titel: Any, kennung: Any, anfrage: str | None, suchwerkzeug: str) -> None:
    if anfrage is None or _ziel_genannt(titel, kennung, anfrage):
        return
    raise FileNotFoundError(
        f"{art} '{_einzeilig(titel, 80)}' (id={kennung}) is not the entry the user named, so it was NOT changed. Only "
        f"change an entry whose title the user named (search with {suchwerkzeug} using the user's words). If no "
        "matching entry exists, tell the user that it was not found – never change a different entry instead."
    )


def _in_anfrage_genannt(eintraege: list[Any], anfrage: str | None, titel: Any) -> Any | None:
    """Der EINE Eintrag, dessen ganzer Titel als ganze Wörter in der Anfrage steht – sonst None (keiner oder mehrere;
    steckt ein Titel in einem längeren, zählt der längere). Live 08.12. (qwen2.5:7b, llama3.2): Modelle übergaben eine
    erfundene ID („1234567890abcdef…“), obwohl der Nutzer den Eintrag beim Namen genannt hatte."""
    if not anfrage:
        return None
    text = " " + " ".join(re.findall(r"\w+", anfrage.casefold())) + " "
    treffer = []
    for eintrag in eintraege:
        woerter = " ".join(re.findall(r"\w+", str(titel(eintrag) or "").casefold()))
        if woerter and suchwoerter(woerter) and f" {woerter} " in text:
            treffer.append((eintrag, woerter))
    treffer = [(e, t) for e, t in treffer if not any(t != u and f" {t} " in f" {u} " for _, u in treffer)]
    return treffer[0][0] if len(treffer) == 1 else None


def _todo_status_aus_anfrage(anfrage: str) -> str | None:
    """Welche ToDos meint die Übersichtsfrage? „erledigte“ → erledigt; „offene“/„noch nicht erledigt“ → aktiv;
    „… auch die erledigten“ → alle; sagt sie „alle“ ohne mehr, entscheidet das Modell (None); sonst aktiv – live 08.12.
    fragte Qwen3.5 bei „Welche ToDos habe ich?“ einmal „alle“ ab."""
    t = absicht.normalisieren(anfrage)
    if re.search(r"\b(?:nicht|noch\s+nicht)\s+(?:\w+\s+){0,2}?(?:erledigt|fertig|abgehakt)\w*|\boffen\w*|\bausstehend\w*"
                 r"|\bnoch\s+(?:zu\s+)?(?:tun|machen|erledigen)\b", t):
        return "aktiv"
    if re.search(r"\b(?:erledigt|fertig|abgehakt|abgeschlossen)\w*", t):
        if re.search(r"\b(?:auch|inklusive|samt|und|mit)\b(?:\s+\w+){0,3}?\s+(?:erledigt|fertig|abgehakt)\w*", t):
            return "alle"
        return "erledigt"
    return None if re.search(r"\balle\w*\b", t) else "aktiv"


def _anhang_aus_anfrage(anfrage: str | None) -> str | None:
    """„Füge meiner Notiz X hinzu: <Text>“ → genau <Text> (ohne umschließende Anführungszeichen). Live 08.12. (llama3.2):
    angehängt wurde „Einkauf: Milch und Eier“ statt „Milch und Eier“."""
    if not anfrage or not absicht.notiz_anhaengen(absicht.normalisieren(anfrage)):
        return None
    teile = re.split(r":(?:\s|$)", anfrage, maxsplit=1)
    text = teile[1].strip() if len(teile) == 2 else ""
    if len(text) >= 2 and text[0] in "„\"“'‚" and text[-1] in "“\"”'‘":
        text = text[1:-1].strip()
    return text or None


def _nur_verlangte_felder(werte: dict[str, Any], anfrage: str | None) -> tuple[dict[str, Any], list[str]]:
    """→ (zu ändernde Felder, ignorierte Felder). Ohne Anfrage: alle übergebenen Felder wie bisher."""
    if anfrage is None:
        return {feld: wert for feld, wert in werte.items() if wert is not None}, []
    text = absicht.normalisieren(anfrage)
    ziel = anfragedatum.zieldatum(anfrage, berlin_heute()) if "datum" in werte else None
    behalten: dict[str, Any] = {}
    ignoriert: list[str] = []
    for feld, wert in werte.items():
        if wert is None:
            continue
        muster = _FELDWORT[feld]
        bezug = bool(re.search(rf"\b(?:{muster})\b", text)) or (feld == "datum" and ziel is not None)
        entfernen = bool(re.search(rf"\b{_ENTFERNEN}\b(?:\s+\S+){{0,6}}?\s+(?:{muster})\b"
                                   rf"|\b(?:{muster})\b(?:\s+\S+){{0,6}}?\s+{_ENTFERNEN}\b", text))
        if not bezug or (not str(wert).strip() and not entfernen):
            ignoriert.append(feld)
            continue
        behalten[feld] = wert
    if ziel is not None and (str(behalten.get("datum") or "").strip()
                             or ("datum" not in behalten and re.search(r"\b(?:verschieb|verleg)\w*\b", text))):
        behalten["datum"] = ziel.isoformat()          # „auf Freitag“: der genannte Tag, nicht das Modelldatum
        ignoriert = [feld for feld in ignoriert if feld != "datum"]
    return behalten, ignoriert


def _termin_aenderung_text(titel: str, aenderungen: dict[str, Any], serie: bool) -> str:
    """Bestätigung für update_appointment aus den GEPRÜFTEN Änderungen (E26 Paket 2, kein Modelltext)."""
    teile = []
    for feld, wert in aenderungen.items():
        if feld == "titel":
            teile.append(f"neuer Titel „{wert}“")
        elif feld == "datum":
            teile.append("am " + _datum_de(wert))
        elif feld == "startzeit":
            teile.append(f"Beginn {wert}" if wert else "Beginn entfernt")
        elif feld == "endzeit":
            teile.append(f"Ende {wert}" if wert else "Ende entfernt")
        elif feld == "ort":
            teile.append(f"Ort {wert}" if wert else "Ort entfernt")
        elif feld == "kategorie":
            teile.append(f"Kategorie {wert}")
        elif feld == "beschreibung":
            teile.append("Beschreibung geändert" if wert else "Beschreibung entfernt")
    return f"Termin „{titel}“{' (ganze Serie)' if serie else ''} geändert: " + ", ".join(teile) + "."


def _termin_uebersicht_text(tage: list[dict[str, Any]], von: date, bis: date) -> str:
    zeitraum = von.strftime("%d.%m.%Y") if von == bis else f"{von.strftime('%d.%m.%Y')} bis {bis.strftime('%d.%m.%Y')}"
    if not any(t["eintraege"] for t in tage):
        return f"Termine {zeitraum}: keine Einträge."
    art = {"kalender": "", "todo": " (ToDo)", "hobby": " (Hobby)", "lernplan": " (Lernplan)"}
    zeilen = [f"Termine {zeitraum}:"]
    for tag in tage:
        zeilen.append(_datum_de(tag["datum"]))
        for e in tag["eintraege"]:
            zeilen.append(f"- {e['uhrzeit'] + ' ' if e.get('uhrzeit') else ''}{e['titel']}{art.get(e.get('quelle', ''), '')}"
                          + (" – erledigt" if e.get("erledigt") else ""))
    return "\n".join(zeilen)


def _suchergebnis(art: str, zeilen: list[str], teilweise: bool, gesamt_woerter: int, gefunden: int, hinweis: str) -> str:
    """Einheitliches Suchergebnis mit IDs (E20 P1, J11/J12): Kopfzeile, eine Zeile je Treffer, Hinweis aufs Folgewerkzeug.

    ``art`` = "notes" bzw. "ToDos". Bei nur teilweiser Übereinstimmung sagt die Kopfzeile das ausdrücklich."""
    kopf = (f"Found {art} (partial match: {gefunden} of {gesamt_woerter} search words; no entry contains all words):"
            if teilweise else f"Found {art} ({len(zeilen)}):")
    rest = len(zeilen) - _TREFFER_ANZEIGE
    gezeigt = zeilen[:_TREFFER_ANZEIGE] + ([f"... and {rest} more; use more specific search words."] if rest > 0 else [])
    return "\n".join([kopf, *gezeigt, hinweis])


def _requested_todo_count(text: str) -> int:
    match = re.search(r"\b(\d+)\s*(?:todos?|to[\s-]?dos?)\b", text, re.IGNORECASE)
    return int(match.group(1)) if match else 1


def _clean_extracted_title(value: str) -> str:
    return value.strip().strip(" \t\r\n\"'`“”„‟.,;:!?-").strip()


_TITEL_STOPP = (
    r"(?:am|um|für|fuer|an|ab|von|vom|bis|ein|in|im|mit|bei|beim|zum|zur|zu|auf|heute|morgen|übermorgen|uebermorgen"
    r"|nächste\w*|naechste\w*|kommende\w*|diese\w*|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag"
    r"|anlegen|eintragen|erstellen|\d\S*)"
)
_TODO_TITEL_STOPP = _TITEL_STOPP[:-1] + r"|hinzu|hinzufügen|hinzufuegen|als|bitte)"


def _extract_request_title(question: str, *, calendar: bool = False) -> str | None:
    if calendar:
        patterns = (
            r"\bmit\s+(?:dem\s+)?titel\s*:?\s*(.+?)(?=\s+(?:für|fuer|am|an|in)\b|[,;.!?]*$)",
            r"\bnamens\s+(.+?)(?=\s+(?:für|fuer|am|an|in)\b|[,;.!?]*$)",
            r"\b(?:termin|kalendereintrag)(?:\s+anlegen)?\s*,\s*(.+?)\s*,\s*(?:für|fuer|am|an)\b",
            # E26 Paket 3 (live, Qwen3.5): „Termin Zahnarzt am Freitag“ → „Zahnarzt“ (bis zu 4 Wörter direkt nach „Termin“,
            # bis zu einer Tages-/Zeitangabe oder Präposition) – vorher erfand das Modell „Zahnarzt Termin“, und der
            # Direktpfad fragte „Welchen Titel soll der Termin haben?“.
            (rf"\b(?:termin|kalendereintrag)\s+(?!{_TITEL_STOPP}\b)"
             rf"([^\s,.;:!?„“\"]+(?:\s+(?!{_TITEL_STOPP}\b)[^\s,.;:!?„“\"]+){{0,3}})"),
        )
    else:
        patterns = (
            r"\bals\s+(?:ein\s+)?(?:todo|to[\s-]?do)\s*:?[ \t]*(.+?)(?=\s+in\s+(?:mein|meine)\b|[,;.!?]*$)",
            r"\b(?:todo|to[\s-]?do)(?:[- ]?(?:liste|bereich))?\s*:\s*(.+?)\s*[\"'“”„‟]?\s*$",
            r"\btrag\w*\s+(.+?)\s+in\s+(?:mein|meine)\s+(?:todo|to[\s-]?do)(?:[- ]?(?:liste|bereich))?\s+ein\b",
            r"\bmit\s+(?:dem\s+)?titel\s*:?\s*(.+?)(?=\s+(?:für|fuer|am|an|in)\b|[,;.!?]*$)",
            r"\bnamens\s+(.+?)(?=\s+(?:für|fuer|am|an|in)\b|[,;.!?]*$)",
            # E26 Paket 4: natürliche Sätze – vorher fragte Jarvis bei „Lege ein ToDo Mathe lernen an“ nach dem Titel.
            # „… ToDo (für morgen) an: Mathe lernen“ → Text nach „: “; „ToDo „Brot und Butter““ → Zitat; sonst bis zu 6
            # Wörter direkt nach „ToDo“, bis zu einer Tages-/Zeitangabe oder Partikel („an“, „hinzu“, „ein“).
            r"\b(?:todo|to[\s-]?do)\b[^:]{0,60}?:\s+(.+?)\s*$",
            r"\b(?:todo|to[\s-]?do)\s+[„\"“‚]([^„\"“”‚‘]{2,80})[“\"”‘]",
            (rf"\b(?:todo|to[\s-]?do)\s+(?!{_TODO_TITEL_STOPP}\b)"
             rf"([^\s,.;:!?„“\"]+(?:\s+(?!{_TODO_TITEL_STOPP}\b)[^\s,.;:!?„“\"]+){{0,5}})"),
        )
    for pattern in patterns:
        match = re.search(pattern, question, re.IGNORECASE)
        if match:
            title = _clean_extracted_title(match.group(1))
            if title:
                return title
    if calendar:
        return _kalendertitel_aus_eintragen(question)
    return None


# ------------------------------------------------------------------ E26 Paket 4: Anlegen in natürlicher Sprache
# Live-nahe Probe 09.12. (Direktpfad, ohne Modell): Alle natürlichen ToDo-Sätze („Lege ein ToDo Mathe lernen für morgen
# an“, „Füge ein ToDo Zahnarzt anrufen hinzu“) endeten mit „Welchen konkreten Titel soll das Todo haben?“; „Neues ToDo: …“,
# „Erinnere mich morgen um 9 Uhr an …“ und „Notiere: …“ bekamen kein Werkzeug; bei Terminen ging „um 10 Uhr“ verloren.
_UHRZEIT_MUSTER = (
    r"\bum\s+(\d{1,2})(?:[:.](\d{2}))?(?:\s*uhr)?\b",
    r"\b(\d{1,2}):(\d{2})(?:\s*uhr)?\b",
    r"\b(\d{1,2})(?:[.:](\d{2}))?\s*uhr\b",
)
_TAGESZEIT_WORT = r"\b(?:früh|frueh|morgens|vormittags?|mittags?|nachmittags?|abends?|nachts?)\b"


def _uhrzeit_aus_anfrage(text: str | None) -> str | None:
    """Die EINE Uhrzeit der Anfrage als HH:MM („um 9 Uhr“, „um 18:30“, „10.15 Uhr“) – sonst None (keine/mehrere)."""
    t = (text or "").lower()
    gefunden = set()
    for muster in _UHRZEIT_MUSTER:
        for treffer in re.finditer(muster, t):
            stunde, minute = int(treffer.group(1)), int(treffer.group(2) or 0)
            if 0 <= stunde <= 23 and 0 <= minute <= 59:
                gefunden.add(f"{stunde:02d}:{minute:02d}")
    return gefunden.pop() if len(gefunden) == 1 else None


def _ohne_uhrzeiten(text: str) -> str:
    for muster in _UHRZEIT_MUSTER:
        text = re.sub(muster, " ", text, flags=re.IGNORECASE)
    return " ".join(text.split())


def _prioritaet_aus_anfrage(text: str | None) -> str | None:
    t = (text or "").lower()
    if re.search(r"\b(?:unwichtig\w*|niedrig\w*\s+priorit\w*|priorit\w*\s+niedrig|nicht\s+(?:so\s+)?(?:wichtig|dringend))", t):
        return "Niedrig"
    if re.search(r"\b(?:wichtig\w*|dringend\w*|hoh\w*\s+priorit\w*|priorit\w*\s+hoch)\b", t):
        return "Hoch"
    return None


def _zeitpunkt_aus_anfrage(text: str) -> tuple[date | None, str | None]:
    """(Tag, Uhrzeit) einer Anfrage. „in 30 Minuten“/„in 2 Stunden“ = ab jetzt; eine Uhrzeit ohne Tag = heute, wenn sie
    noch kommt, sonst morgen; ein Tag ohne Uhrzeit bleibt ohne Uhrzeit (keine erfundene Standardzeit)."""
    jetzt = berlin_now()
    relativ = re.search(r"\bin\s+(\d{1,3}|einer|einem|zwei|drei|vier|fünf|fuenf|zehn|zwanzig|dreißig|dreissig)\s+"
                        r"(minute|minuten|stunde|stunden)\b", text, re.IGNORECASE)
    if relativ:
        zahl = {"einer": 1, "einem": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "fuenf": 5, "zehn": 10,
                "zwanzig": 20, "dreißig": 30, "dreissig": 30}.get(relativ.group(1).lower())
        zahl = zahl if zahl is not None else int(relativ.group(1))
        ziel = jetzt + (timedelta(hours=zahl) if relativ.group(2).lower().startswith("stunde") else timedelta(minutes=zahl))
        return ziel.date(), ziel.strftime("%H:%M")
    tag = datum_aus_natuerlicher_angabe(text, heute=jetzt.date()) or anfragedatum.zieldatum(text, jetzt.date())
    zeit = _uhrzeit_aus_anfrage(text)
    if zeit and tag is None:
        tag = jetzt.date() if zeit > jetzt.strftime("%H:%M") else jetzt.date() + timedelta(days=1)
    return tag, zeit


def _erinnerung_aus_anfrage(question: str) -> dict[str, Any] | None:
    """„Erinnere mich morgen um 9 Uhr an den Anruf bei Oma“ → ToDo „Anruf bei Oma“, fällig morgen 09:00, Erinnerung
    morgen 09:00. Ohne Uhrzeit: fälliges ToDo ohne Erinnerung. Ohne Titel: None (Rückfrage)."""
    treffer = re.search(r"\berinner\w*\s+mich\b", question, re.IGNORECASE)
    if not treffer:
        return None
    tag, zeit = _zeitpunkt_aus_anfrage(question)
    rest = question[treffer.end():]
    rest = re.sub(r"\bin\s+\S+\s+(?:minute|minuten|stunde|stunden)\b", " ", rest, flags=re.IGNORECASE)
    rest = _ohne_uhrzeiten(anfragedatum.ohne_angaben_im_text(rest, berlin_heute()))
    rest = re.sub(_TAGESZEIT_WORT, " ", rest, flags=re.IGNORECASE)
    rest = re.sub(r"^\W*(?:(?:bitte|nochmal|noch\s+einmal|daran|dran|am|um|an|den|die|das|dem|der|meinen?|meine[mnrs]?"
                  r"|unseren?|unsere[mnrs]?)\W+)*", "", rest.strip(), flags=re.IGNORECASE)
    titel = _clean_extracted_title(re.sub(r"\s+zu\s+(\w+en)\s*$", r" \1", rest.strip()))     # „… zu bezahlen“
    if not _is_concrete_title(titel):
        return None
    argumente: dict[str, Any] = {"titel": titel[:1].upper() + titel[1:]}
    if tag is not None:
        argumente["datum"] = tag.isoformat()
    if zeit is not None:
        argumente["uhrzeit"] = zeit
        argumente["erinnerung"] = f"{tag.isoformat()} {zeit}"
    return argumente


def _notiz_aus_anfrage(question: str) -> dict[str, Any] | None:
    """„Notiere: Ideen für das Referat“ / „Neue Notiz: …“ → Notiz mit diesem Text (Titel = erste Zeile, gekürzt);
    „Erstelle eine Notiz Einkauf mit Milch und Eier“ / „Notiz Einkauf: Milch“ → Titel „Einkauf“, Inhalt dahinter."""
    text = (question or "").strip()
    frei = re.match(r"^\s*(?:notier\w*(?:\s+(?:dir|mir|bitte))*|(?:neue\s+)?notiz)\s*:\s*(.+)$", text,
                    re.IGNORECASE | re.DOTALL) or re.match(r"^\s*notier\w*(?:\s+(?:dir|mir|bitte))*\s+(.+)$", text,
                                                           re.IGNORECASE | re.DOTALL)
    if frei:
        inhalt = frei.group(1).strip()
        titel = _clean_extracted_title(_einzeilig(inhalt.splitlines()[0], 60)) if inhalt else ""
        return {"titel": titel, "inhalt": inhalt} if _is_concrete_title(titel) else None
    benannt = re.search(r"\bnotiz\s+(?:namens\s+|mit\s+dem\s+titel\s+)?[„\"“]?([^:„\"“”\n]{2,60}?)[“\"”]?"
                        r"(?:\s*:\s+|\s+mit\s+(?:dem\s+inhalt\s+)?)(.+)$", text, re.IGNORECASE | re.DOTALL)
    if benannt and re.search(r"\b(?:erstell\w*|anleg\w*|leg\w*(?:\s+\w+){0,4}\s+an|neue\w*|mach\w*)\b", text, re.IGNORECASE):
        titel, inhalt = _clean_extracted_title(benannt.group(1)), benannt.group(2).strip()
        if _is_concrete_title(titel) and inhalt:
            return {"titel": titel, "inhalt": inhalt}
    return None


def _kalendertitel_aus_eintragen(question: str) -> str | None:
    """„Trag morgen um 15 Uhr Training in meinen Kalender ein“ → „Training“: das, was zwischen „trag(e)“ und
    „in meinen/den Kalender“ steht, ohne Tages-/Zeitangaben und Füllwörter."""
    treffer = re.search(r"\btrag\w*\s+(.+?)\s+in\s+(?:meinen|meine|den|die)\s+(?:kalender|terminkalender|termine)\b",
                        question, re.IGNORECASE)
    if not treffer:
        return None
    mitte = _ohne_uhrzeiten(anfragedatum.ohne_angaben_im_text(treffer.group(1), berlin_heute()))
    mitte = re.sub(_TAGESZEIT_WORT, " ", mitte, flags=re.IGNORECASE)
    woerter = [w for w in mitte.split() if not re.fullmatch(
        r"(?:bitte|mal|mir|am|um|ab|für|fuer|den|die|das|dem|der|einen?|eine[mnrs]?|termin|kalendereintrag)", w,
        re.IGNORECASE)]
    titel = _clean_extracted_title(" ".join(woerter))
    return titel if _is_concrete_title(titel) and len(woerter) <= 6 else None


def _make_pending_action(
    tool_name: str,
    arguments: dict[str, Any],
    missing_field: str,
    question: str,
    remaining: int = 3,
) -> dict[str, Any]:
    return {
        "tool_name": tool_name,
        "arguments": dict(arguments),
        "missing_field": missing_field,
        "remaining": remaining,
        "original_request": question,
    }


def _pending_clarification(pending: dict[str, Any], prompt: str, *, remaining: int | None = None) -> dict[str, Any]:
    updated = dict(pending)
    updated["remaining"] = pending.get("remaining", 3) - 1 if remaining is None else remaining
    if updated["remaining"] <= 0:
        return {"kind": "expired", "prompt": "Die offene Anfrage ist abgelaufen. Es wurde nichts ausgeführt."}
    return {"kind": "clarification", "prompt": prompt, "pending": updated}


def _resolve_pending_action(question: str, pending: dict[str, Any]) -> dict[str, Any]:
    normalized = " ".join(question.casefold().split())
    if re.search(r"\b(?:abbrechen|vergiss es|doch nicht|stopp|cancel)\b", normalized) or re.search(
        r"\b(?:kein(?:e|en|em|er|es)?|nicht)\b.{0,30}\b(?:todo|to[\s-]?do|termin|kalender)\b",
        normalized,
    ):
        return {"kind": "cancel", "prompt": "Okay, ich habe die offene Aktion verworfen. Es wurde nichts ausgeführt."}

    if re.search(r"\b(?:hi|hallo|moin|hey|was kannst du|suche|such|zeige|öffne|oeffne)\b", normalized):
        return {"kind": "clear_pending"}

    new_intent = DLiveInternalTools.direct_action_for_request(question)
    if new_intent is not None:
        return new_intent
    if "?" in question or len(normalized.split()) > 8:
        return {"kind": "clear_pending"}

    field = pending.get("missing_field")
    arguments = dict(pending.get("arguments", {}))
    source = f"{pending.get('original_request', '')} {question}".strip()
    tool_name = pending.get("tool_name")
    if field == "titel":
        title = _clean_extracted_title(question)
        if not title or title.isdigit() or re.fullmatch(r"(?:egal|irgendwas|beliebig|ja|nein|okay|ok)", title.casefold()):
            return _pending_clarification(pending, "Bitte nenne einen konkreten Titel; eine Zahl oder „egal“ reicht dafür nicht.")
        arguments["titel"] = title
        if tool_name == "create_calendar_event" and not arguments.get("datum"):
            next_pending = _make_pending_action(tool_name, arguments, "datum", source, pending.get("remaining", 3))
            return {"kind": "clarification", "prompt": "Für welchen Tag soll der Termin sein?", "pending": next_pending}
        return {"kind": "execute", "tool_name": tool_name, "arguments": arguments, "source_text": source}
    if field == "datum":
        requested_date = datum_aus_natuerlicher_angabe(question, heute=berlin_heute(), allow_bare_weekday=True)
        if requested_date is None:
            return _pending_clarification(pending, "Für welchen konkreten Tag soll der Termin sein?")
        arguments["datum"] = requested_date.isoformat()
        return {"kind": "execute", "tool_name": tool_name, "arguments": arguments, "source_text": source}
    if field == "count":
        count = int(normalized) if normalized.isdigit() else 0
        if not 1 <= count <= 20:
            return _pending_clarification(pending, "Bitte nenne eine Anzahl von 1 bis 20.")
        arguments["anzahl"] = count
        return {"kind": "clarification", "prompt": "Soll ich passende kurze Titel auswählen?", "pending": _make_pending_action(tool_name, arguments, "choice", source)}
    if field == "choice":
        titles = list(_VORGEGEBENE_TODO_TITEL[:arguments.get("anzahl", 1)])
        return {"kind": "execute", "tool_name": tool_name, "arguments": {"anzahl": len(titles), "todos": titles}, "source_text": source}
    return {"kind": "clear_pending"}


# Werkzeuge, die die Anfrage des Nutzers mitbekommen (``user_request``) – siehe „Schreiben nur, was der Nutzer verlangt“.
_MIT_ANFRAGE = frozenset({
    "create_calendar_event", "list_todos", "list_appointments", "update_todo", "complete_todo", "append_to_note",
    "update_appointment", "delete_todo", "delete_appointment", "delete_note",       # E26 Paket 2
    "complete_appointment",                                                          # Phase 0, 10.12.2026
})


def _is_concrete_title(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    return value.strip().casefold() not in {"null", "none", "undefined", "n/a", "keine angabe"}


class DLiveInternalTools:
    """
    High-level tools that allow Jarvis to interact directly with DLive's internals.
    This is the 'Divine Connection' between the AI and the App.
    """
    def __init__(self):
        self.todo_service = ToDoService()
        self.note_service = NoteService()
        self._desktop = None
        self.learning_plan_service = LearningPlanService(LERNPLAN_ORDNER)
        self.calendar_manager = KalenderManager(
            kalender_ordner=KALENDER_ORDNER,
            todo_ordner=AKTIVE_TODOS,
            hobby_ordner=HOBBY_ORDNER,
            lernplan_ordner=LERNPLAN_ORDNER,
            todo_service=self.todo_service,
        )

    @property
    def desktop(self):
        """Maus/Tastatur-Steuerung wird erst beim ersten Zugriff geladen.

        pyautogui benötigt eine grafische Sitzung; ein Import beim Programmstart
        ließ DLive auf Systemen ohne Display (CI, Server, manche Linux-Setups)
        gar nicht erst starten.
        """
        if getattr(self, "_desktop", None) is None:
            try:
                from src.infrastructure.desktop.controller import DesktopController
            except ImportError as exc:      # optionales Paket (requirements-optional.txt; Lizenz siehe docs/)
                raise NotImplementedError("Die Desktop-Steuerung ist nicht installiert (optionales Paket „pyautogui“). "
                                          "Alle anderen Funktionen arbeiten ohne sie.") from exc
            self._desktop = DesktopController()
        return self._desktop

    @desktop.setter
    def desktop(self, value) -> None:
        self._desktop = value

    def execute(self, tool_name: str, params: Dict[str, Any]) -> str:
        """Routes a tool request to the correct internal function."""
        result = self.execute_result(tool_name, params)
        if result["success"]:
            return str(result["result"])
        return f"Error: {result['error']['message']}"

    def tool_schemas(self) -> list[dict[str, Any]]:
        definitions = {
            "create_todo": ("Create one or more active ToDos", {"titel": {"type": "string"}, "beschreibung": {"type": "string"}, "prioritaet": {"type": "string"}, "datum": {"type": "string", "description": "YYYY-MM-DD or empty"}, "uhrzeit": {"type": "string", "description": "HH:MM or empty"}, "kategorie": {"type": "string"}, "anzahl": {"type": "integer", "minimum": 1, "maximum": 20}, "todos": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 20}, "erinnerung": {"type": "string", "description": "YYYY-MM-DD HH:MM – only if the user asked to be reminded"}}, ["titel"]),
            "complete_todo": ("Mark an active ToDo as completed, by the id from search_todos", {"todo_id": {"type": "string"}}, ["todo_id"]),
            "list_todos": ("List the user's ToDos with id, title, status and due date", {"status": {"type": "string", "enum": ["aktiv", "erledigt", "alle"], "description": "aktiv (default), erledigt or alle"}, "bis_datum": {"type": "string", "description": "optional: only ToDos due on or before this date (YYYY-MM-DD or heute/morgen/Freitag)"}}, []),
            "update_todo": ("Change an existing ToDo by its id: title, description, due date, time, priority or category", {"todo_id": {"type": "string"}, "titel": {"type": "string"}, "beschreibung": {"type": "string"}, "datum": {"type": "string", "description": "YYYY-MM-DD, a word like morgen/Freitag, or empty to remove"}, "uhrzeit": {"type": "string", "description": "HH:MM or empty to remove"}, "prioritaet": {"type": "string", "description": "Niedrig, Mittel, Hoch or empty"}, "kategorie": {"type": "string"}}, ["todo_id"]),
            "list_appointments": ("List calendar entries (appointments, due ToDos, learning steps) for a date range", {"von": {"type": "string", "description": "start date YYYY-MM-DD or heute/morgen/Freitag"}, "bis": {"type": "string", "description": "end date (optional, default = von); at most 62 days"}}, ["von"]),
            # E26 Paket 2: Termine suchen und ändern; Einträge löschen (Löschen fragt den Nutzer immer vorher, siehe tool_registry)
            "search_appointments": ("Search the user's own calendar appointments by words; returns id, title, date and time of each match", {"query": {"type": "string"}}, ["query"]),
            "update_appointment": ("Change an existing calendar appointment by its id from search_appointments: title, date, start or end time, place, category or description", {"termin_id": {"type": "string"}, "titel": {"type": "string"}, "datum": {"type": "string", "description": "YYYY-MM-DD or a word like morgen/Freitag"}, "startzeit": {"type": "string", "description": "HH:MM or empty to remove"}, "endzeit": {"type": "string", "description": "HH:MM or empty to remove"}, "ort": {"type": "string"}, "kategorie": {"type": "string", "enum": list(KATEGORIE_FARBEN)}, "beschreibung": {"type": "string"}}, ["termin_id"]),
            "complete_appointment": ("Mark one calendar appointment as done by its id from search_appointments (not for series)", {"termin_id": {"type": "string"}}, ["termin_id"]),
            "delete_todo": ("Delete one ToDo permanently by its id from search_todos; the user is asked to confirm", {"todo_id": {"type": "string"}}, ["todo_id"]),
            "delete_appointment": ("Delete one calendar appointment by its id from search_appointments; the user is asked to confirm", {"termin_id": {"type": "string"}}, ["termin_id"]),
            "delete_note": ("Move one note to the trash by its id from search_notes (it can be restored there); the user is asked to confirm", {"note_id": {"type": "string"}}, ["note_id"]),
            "append_to_note": ("Append text to the end of an existing note by its id from search_notes", {"note_id": {"type": "string"}, "text": {"type": "string"}}, ["note_id", "text"]),
            "search_todos": ("Search active and completed ToDos by words; returns id, title and status of each match", {"query": {"type": "string"}}, ["query"]),
            "create_note": ("Create a note", {"titel": {"type": "string"}, "inhalt": {"type": "string"}, "ordner": {"type": "string"}}, ["titel", "inhalt"]),
            "search_notes": ("Search the user's saved notes by words; returns id and title of each match", {"query": {"type": "string"}}, ["query"]),
            "read_note": ("Read the full contents of a note by the id from search_notes", {"note_id": {"type": "string"}}, ["note_id"]),
            "create_file": ("Create a new Word document on the Desktop", {"datei_name": {"type": "string"}, "inhalt": {"type": ["string", "array"], "items": {"type": "string"}, "description": "Document text, or a list of lines"}}, ["datei_name", "inhalt"]),
            "read_file": ("Read the actual text of an existing Word document on the Desktop", {"datei_name": {"type": "string"}}, ["datei_name"]),
            "click": ("Click the desktop only when the user explicitly requested it", {"x": {"type": "integer"}, "y": {"type": "integer"}}, ["x", "y"]),
            "type": ("Type on the desktop only when the user explicitly requested it", {"text": {"type": "string"}}, ["text"]),
            "screenshot": ("Capture the desktop only when the user explicitly requested it", {}, []),
            "create_calendar_event": ("Create and verify a calendar event", {"titel": {"type": "string"}, "datum": {"type": "string", "description": "YYYY-MM-DD"}, "startzeit": {"type": "string", "description": "HH:MM or empty"}, "kategorie": {"type": "string", "enum": list(KATEGORIE_FARBEN)}, "beschreibung": {"type": "string"}}, ["titel", "datum"]),
            "list_learning_plans": ("Read the existing learning plans and their IDs", {}, []),
            "add_learning_steps": ("Append concrete learning steps to an existing plan by ID", {"plan_id": {"type": "string"}, "steps": {"type": "array", "items": {"type": "object", "properties": {"text": {"type": "string"}, "faellig_am": {"type": "string"}, "dauer_minuten": {"type": "integer"}}, "required": ["text"]}}}, ["plan_id", "steps"]),
        }
        return [
            {"type": "function", "function": {"name": name, "description": description,
             "parameters": {"type": "object", "properties": properties, "required": required, "additionalProperties": False}}}
            for name, (description, properties, required) in definitions.items()
        ]

    def tool_schemas_for_request(self, question: str) -> list[dict[str, Any]]:
        schritte = absicht.schritte(question)
        if schritte:
            # E26 Paket 3: die Werkzeuge ALLER Schritte – je Schritt so gefiltert wie eine einzelne Anfrage dieses Wortlauts.
            alle = {schema["function"]["name"]: schema for schema in self.tool_schemas()}
            gesammelt: dict[str, dict[str, Any]] = {}
            for schritt in schritte:
                geroutet = {s["function"]["name"]: s for s in self.tool_schemas_for_request(schritt.text)}
                for name in schritt.werkzeuge:
                    gesammelt.setdefault(name, geroutet.get(name) or alle[name])
            return list(gesammelt.values())
        normalized = absicht.normalisieren(question)
        if normalized and notizabsicht(question) is not None:
            # F21/F24-K2: Eine erkannte Frage zu eigenen Notizen (Inhalt oder Titel) bekommt IMMER die nur lesenden
            # Notizwerkzeuge – dieselbe Entscheidung wie die Aufgabenklassifikation, die diese Erkennung zuerst prüft.
            # Vorher verhinderten ein erwähntes „ToDo“ oder ein „nicht“ im Satz die Werkzeuge, obwohl die Klassifikation
            # eine Notizaufgabe sah (Folge: „blocked“ mit der irreführenden Begründung „kein Notizwerkzeug freigegeben“).
            return [schema for schema in self.tool_schemas() if schema["function"]["name"] in {"search_notes", "read_note"}]
        schemas = self.tool_schemas()

        def nur(*namen):
            return [schema for schema in schemas if schema["function"]["name"] in namen]

        # E26 Paket 1: Anhängen vor der Verneinungssperre – sie prüft den ganzen Satz, beim Anhängen zählt aber nur der
        # Auftrag vor „: “ („Füge meiner Notiz X hinzu: Termin nicht vergessen“ ist kein verneinter Auftrag).
        if absicht.notiz_anhaengen(normalized):
            return nur("search_notes", "append_to_note")
        # E26 Paket 4: „Notiere: …“ – vor der Verneinungssperre, denn der Text dahinter ist Inhalt.
        if _notiz_aus_anfrage(question) is not None:
            return nur("create_note")
        if not normalized or re.search(
            r"\b(?:kein(?:e|en|em|er|es)?|nicht|niemals|stop)\b.{0,50}\b(?:todo|to[\s-]?do|termin|kalender|notiz|datei|lernplan)\b",
            normalized,
        ):
            return []
        # E26 Paket 4: „Erinnere mich … an …“ = ToDo mit Fälligkeit und Erinnerung (vorher: kein Werkzeug).
        if re.search(r"\berinner\w*\s+mich\b", normalized) and not re.search(r"\b(?:nicht|nie|niemals)\b", normalized):
            schema = next(schema for schema in schemas if schema["function"]["name"] == "create_todo")
            felder = {"titel", "datum", "uhrzeit", "erinnerung"} | ({"prioritaet"} if _prioritaet_aus_anfrage(question) else set())
            schema["function"]["parameters"]["properties"] = {
                feld: definition for feld, definition in schema["function"]["parameters"]["properties"].items() if feld in felder
            }
            return [schema]

        action = re.search(
            # {0,8} wie in direct_action_for_request: mit {0,5} wurde z. B. "lege fuer den
            # kommenden Montag einen Termin an" als Aktion erkannt, bekam aber kein Schema.
            r"\b(?:erstell\w*|anleg\w*|leg\w*(?:\s+[\w-]+){0,8}\s+an|"
            r"trag\w*|eintrag\w*|mach\w*|füg\w*|fueg\w*|hinzufueg\w*|hinzufüg\w*|create|add|schedule|plan\w*"
            r"|neue[nrs]?)\b",            # E26 Paket 4: „Neues ToDo: …“
            normalized,
        )
        todo_requested = bool(re.search(r"\b(?:todos?|to[\s-]?dos?)\b", normalized))
        calendar_requested = bool(re.search(r"\b(?:kalender(?:[\s-]?eintrag)?|termin(?:e)?)\b", normalized))

        # Bearbeiten und Abfragen – dieselbe Erkennung wie die Aufgabenklassifikation (dlive_absicht).
        # E26 Paket 2: Löschen (immer mit Bestätigung des Nutzers, tool_registry) und Termine ändern – je erst suchen.
        # Massenlöschungen („alle erledigten ToDos“) bekommen kein Löschwerkzeug (Hinweis kommt aus dem Direktpfad).
        geloescht = absicht.loeschen(normalized)
        if geloescht is not None:
            if absicht.massenloeschung(normalized):
                return []
            return nur(*{"todo": ("search_todos", "delete_todo"), "termin": ("search_appointments", "delete_appointment"),
                         "notiz": ("search_notes", "delete_note")}[geloescht])
        if absicht.termin_erledigen(normalized):          # Phase 0, 10.12.2026
            return nur("search_appointments", "complete_appointment")
        if absicht.termin_aendern(normalized):
            return nur("search_appointments", "update_appointment")
        # E20 P1 (J12): Ein ToDo als erledigt markieren braucht zuerst die ID (search_todos), dann complete_todo.
        # Nur bei ausdrücklicher Aufforderung; jedes „nicht“ im Satz verhindert es, ebenso ein Anlege-Auftrag.
        if absicht.todo_erledigen(normalized):
            return nur("search_todos", "complete_todo")
        # E26 Paket 1: Ändern und Übersichten bekamen vorher kein Werkzeug („Welche ToDos habe ich?“ lief ohne Daten).
        if absicht.todo_aendern(normalized):
            return nur("search_todos", "update_todo")
        todos_gefragt, termine_gefragt = absicht.uebersicht(normalized)
        if todos_gefragt or termine_gefragt:
            return nur(*((("list_todos", "search_todos") if todos_gefragt else ())
                         + (("list_appointments",) if termine_gefragt else ())))

        if action and todo_requested:
            schema = next(schema for schema in schemas if schema["function"]["name"] == "create_todo")
            requested_fields = set()
            requested_count = _requested_todo_count(normalized)
            field_patterns = {
                "beschreibung": r"\b(?:beschreibung|erklär|erkl[aä]r|details?)\b",
                "datum": r"\b(?:datum|fällig|faellig|heute|morgen|übermorgen|uebermorgen|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b|\b\d{4}-\d{2}-\d{2}\b",
                "uhrzeit": r"\b(?:uhrzeit|um\s+\d{1,2}(?::\d{2})?\s*(?:uhr)?)\b",
                "kategorie": r"\b(?:kategorie|kategorisiert|schule|arbeit|privat|training)\b",
                "prioritaet": r"\b(?:priorität|prioritaet|dringend|wichtig|hohe priorität|niedrige priorität)\b",
            }
            for field, pattern in field_patterns.items():
                if re.search(pattern, normalized):
                    requested_fields.add(field)
            # E26 Paket 4: dieselbe Erkennung wie der Direktpfad – sonst filterte das Hauptprogramm dessen Felder wieder
            # heraus (z. B. „am 12.12.“ oder „18:30“ ohne „um“).
            if datum_aus_natuerlicher_angabe(question, heute=berlin_heute()) or anfragedatum.zieldatum(question, berlin_heute()):
                requested_fields.add("datum")
            if _uhrzeit_aus_anfrage(question):
                requested_fields.update({"datum", "uhrzeit"})
            if _prioritaet_aus_anfrage(question):
                requested_fields.add("prioritaet")
            if requested_count > 1:
                requested_fields.update({"anzahl", "todos"})
            properties = schema["function"]["parameters"]["properties"]
            schema["function"]["parameters"]["properties"] = {
                field: definition for field, definition in properties.items()
                if field == "titel" or field in requested_fields
            }
            return [schema]

        if action and calendar_requested:
            schema = next(schema for schema in schemas if schema["function"]["name"] == "create_calendar_event")
            requested_fields = {"titel", "datum"}
            if re.search(r"\bum\s+\d{1,2}(?::\d{2})?\s*(?:uhr)?\b|\b\d{1,2}:\d{2}\b", normalized) or _uhrzeit_aus_anfrage(question):
                requested_fields.add("startzeit")
            if re.search(r"\b(?:kategorie|kategorisiert|schule|arbeit|privat|training|lernen)\b", normalized):
                requested_fields.add("kategorie")
            if re.search(r"\b(?:beschreibung|notiz|details?)\b", normalized):
                requested_fields.add("beschreibung")
            properties = schema["function"]["parameters"]["properties"]
            schema["function"]["parameters"]["properties"] = {
                field: definition for field, definition in properties.items() if field in requested_fields
            }
            return [schema]

        if re.search(r"\b(?:desktop|bildschirm|oberflaeche|oberfläche|fenster|notepad)\b", normalized):
            desktop_action = []
            if re.search(r"\b(?:tippe|schreibe|eingabe|type)\b", normalized):
                desktop_action.append("type")
            if re.search(r"\b(?:klicke|klick|click)\b", normalized):
                desktop_action.append("click")
            if re.search(r"\b(?:screenshot|bildschirmfoto|capture)\b", normalized):
                desktop_action.append("screenshot")
            return [schema for schema in schemas if schema["function"]["name"] in desktop_action]

        notiz_bezug = re.search(
            r"\b(?:notiz\w*|mitschrift\w*|aufschrieb\w*|aufzeichnung\w*|lernzettel\w*|zusammenfassung(?:en)?|unterlage\w*)\b",
            normalized,
        )
        suchabsicht = re.search(r"\b(?:such\w*|find\w*|search|zeig\w*|öffne\w*|oeffne\w*|wo (?:ist|sind|steht|stehen))\b", normalized)
        # Eigene Notizen zusammenfassen/auswerten braucht Lesezugriff (nur lesend: search_notes/read_note).
        eigene_notizen = re.search(
            r"\b(?:mein\w*|unser\w*)\s+(?:\w+\s+){0,2}(?:notiz\w*|mitschrift\w*|aufschrieb\w*|aufzeichnung\w*|lernzettel\w*|unterlage\w*)",
            normalized,
        )
        leseabsicht = re.search(
            r"\b(?:fass\w*\s+(?:\w+\s+){0,6}zusammen|zusammenfassen|zusammenfassung\s+(?:meiner|meine[rn]?|von\s+meinen?)"
            r"|lies|lese\w*|durchsuch\w*|werte?\s+(?:\w+\s+){0,4}aus|auswerten|analysier\w*)\b",
            normalized,
        )
        if ((notiz_bezug and suchabsicht) or (eigene_notizen and leseabsicht)) and not todo_requested and not calendar_requested:
            return [schema for schema in schemas if schema["function"]["name"] in {"search_notes", "read_note"}]

        if action and re.search(r"\b(?:notiz|notizen)\b", normalized):
            if re.search(r"\b(?:such|find|search)\w*\b", normalized):
                return [schema for schema in schemas if schema["function"]["name"] == "search_notes"]
            return [schema for schema in schemas if schema["function"]["name"] == "create_note"]

        if re.search(r"\b(?:such|find|search)\w*\b", normalized) and todo_requested:
            return [schema for schema in schemas if schema["function"]["name"] == "search_todos"]

        if action and re.search(r"\b(?:word-datei|dokument|datei)\b", normalized):
            return [schema for schema in schemas if schema["function"]["name"] == "create_file"]

        if action and re.search(r"\b(?:lernplan|lernschritt)\w*\b", normalized):
            name = "add_learning_steps" if re.search(r"\b(?:schritt|schritte)\b", normalized) else "list_learning_plans"
            return [schema for schema in schemas if schema["function"]["name"] == name]

        return []

    @staticmethod
    def clarification_for_request(question: str) -> str | None:
        intent = DLiveInternalTools.direct_action_for_request(question)
        return intent.get("prompt") if intent and intent.get("kind") == "clarification" else None

    @staticmethod
    def direct_action_for_request(
        question: str, pending: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        if pending:
            return _resolve_pending_action(question, pending)
        if absicht.massenloeschung(absicht.normalisieren(question)):
            # E26 Paket 2: Jarvis löscht nur einzelne, benannte Einträge – jeweils nach Bestätigung. Nichts ausgeführt.
            return {"kind": "clarification", "pending": None, "prompt": (
                "Ich lösche nur einzelne Einträge, die du mit Namen nennst – und jeden erst nach deiner Bestätigung. "
                "Mehrere auf einmal lösche ich nicht. Es wurde nichts gelöscht.")}
        if absicht.schritte(question):
            # E26 Paket 3: Mehrstufige Aufträge laufen über die Werkzeugschleife – sonst legte der Direktpfad nur den
            # ersten Teil an und meldete „erledigt“.
            return None
        if absicht.bearbeitung(absicht.normalisieren(question)):
            # E26 Paket 1: Bearbeitungen laufen über die Werkzeugschleife (erst suchen, dann ändern/anhängen) – sonst legte
            # z. B. „Füge meiner Notiz X hinzu: ToDo-Liste prüfen“ hier direkt ein NEUES ToDo an.
            return None
        normalized = " ".join(question.casefold().split())
        # E26 Paket 4: „Notiere: …“ / „Neue Notiz: …“ – der Text dahinter ist Inhalt (auch ein „nicht“ darin).
        notiz = _notiz_aus_anfrage(question)
        if notiz is not None:
            return {"kind": "execute", "tool_name": "create_note", "arguments": notiz, "source_text": question}
        if re.search(
            r"\b(?:kein(?:e|en|em|er|es)?|nicht|niemals|stop)\b.{0,50}\b(?:todo|to[\s-]?do|termin|kalender)\b",
            normalized,
        ):
            return None
        if re.search(r"\b(?:ich will|möchte|moechte)\s+(?:es|das)\s+(?:hinzufügen|hinzufuegen|eintragen)\b", normalized):
            return {"kind": "clarification", "prompt": "Was genau möchtest du hinzufügen und wohin?", "pending": None}
        # E26 Paket 4: „Erinnere mich morgen um 9 Uhr an …“ = ToDo mit Fälligkeit und Erinnerung (vorher: kein Werkzeug).
        if re.search(r"\berinner\w*\s+mich\b", normalized) and not re.search(r"\b(?:nicht|nie|niemals)\b", normalized):
            erinnerung = _erinnerung_aus_anfrage(question)
            if erinnerung is not None:
                return {"kind": "execute", "tool_name": "create_todo", "arguments": erinnerung, "source_text": question}
            tag, zeit = _zeitpunkt_aus_anfrage(question)
            offen = {k: v for k, v in (("datum", tag.isoformat() if tag else None), ("uhrzeit", zeit),
                                       ("erinnerung", f"{tag.isoformat()} {zeit}" if tag and zeit else None)) if v}
            return {"kind": "clarification", "prompt": "Woran soll ich dich erinnern?",
                    "pending": _make_pending_action("create_todo", offen, "titel", question)}

        todo_intent = bool(re.search(r"\b(?:todos?|to[\s-]?dos?)(?:[\s-]?(?:liste|bereich))?\b", normalized))
        calendar_intent = bool(re.search(r"\b(?:termin(?:eintrag)?|kalender(?:[\s-]?eintrag)?)\b", normalized))
        action_intent = bool(re.search(
            r"\b(?:erstelle?\w*|anleg\w*|leg\w*(?:\s+[\w-]+){0,8}\s+an|"
            r"trag\w*|eintrag\w*|füg\w*|fueg\w*|hinzufüg\w*|hinzufueg\w*|add|append|neue[nrs]?)\b",
            absicht.normalisieren(question),       # ohne Satzzeichen: „Lege ein ToDo „Brot …“ an“ (E26 Paket 4)
        ))
        if not action_intent:
            if re.search(r"\b(?:ich will|möchte|moechte)\s+(?:es|das)\s+(?:hinzufügen|hinzufuegen|eintragen)\b", normalized):
                return {"kind": "clarification", "prompt": "Was genau möchtest du hinzufügen und wohin?", "pending": None}
            return None

        if todo_intent:
            count = _requested_todo_count(normalized)
            if count > 20:
                return {"kind": "clarification", "prompt": "Ich kann höchstens 20 Todos auf einmal anlegen. Wie viele sollen es sein?", "pending": None}
            title = _extract_request_title(question, calendar=False)
            names_are_free = bool(re.search(
                r"\b(?:egal|beliebig|irgendwas|irgendetwas|deiner wahl|du entscheidest)\b",
                normalized,
            ))
            if not title and names_are_free:
                titles = list(_VORGEGEBENE_TODO_TITEL[:count])
                arguments = {"titel": titles[0]} if count == 1 else {"anzahl": count, "todos": titles}
                return {"kind": "execute", "tool_name": "create_todo", "arguments": arguments, "source_text": question}
            if not title:
                pending_action = _make_pending_action(
                    "create_todo", {"anzahl": count}, "titel", question
                )
                return {"kind": "clarification", "prompt": "Welchen konkreten Titel soll das Todo haben?", "pending": pending_action}
            arguments = {"titel": title}
            if count > 1:
                arguments["anzahl"] = count
            # E26 Paket 4: Tag, Uhrzeit und Priorität aus dem Satz („… für morgen um 18 Uhr“, „wichtiges ToDo …“).
            if datum_aus_natuerlicher_angabe(question, heute=berlin_heute()) or anfragedatum.zieldatum(question, berlin_heute()) \
                    or _uhrzeit_aus_anfrage(question):
                tag, zeit = _zeitpunkt_aus_anfrage(question)
                if tag is not None:
                    arguments["datum"] = tag.isoformat()
                if zeit is not None:
                    arguments["uhrzeit"] = zeit
            if _prioritaet_aus_anfrage(question):
                arguments["prioritaet"] = _prioritaet_aus_anfrage(question)
            return {"kind": "execute", "tool_name": "create_todo", "arguments": arguments, "source_text": question}

        if calendar_intent:
            title = _extract_request_title(question, calendar=True)
            # E26 Paket 3: auch „am Freitag“ mitten im Satz (vorher Rückfrage „Für welchen Tag soll der Termin sein?“).
            requested_date = (datum_aus_natuerlicher_angabe(question, heute=berlin_heute())
                              or anfragedatum.zieldatum(question, berlin_heute()))
            arguments = {}
            if title:
                arguments["titel"] = title
            if requested_date:
                arguments["datum"] = requested_date.isoformat()
            if _uhrzeit_aus_anfrage(question):          # E26 Paket 4: vorher ging „um 10 Uhr“ verloren
                arguments["startzeit"] = _uhrzeit_aus_anfrage(question)
            missing = "titel" if not title else "datum" if not requested_date else None
            if missing:
                prompt = "Welchen Titel soll der Termin haben?" if missing == "titel" else "Für welchen Tag soll der Termin sein?"
                pending_action = _make_pending_action("create_calendar_event", arguments, missing, question)
                return {"kind": "clarification", "prompt": prompt, "pending": pending_action}
            return {"kind": "execute", "tool_name": "create_calendar_event", "arguments": arguments, "source_text": question}
        return None

    def filter_tool_arguments_for_request(
        self, question: str, tool_name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        normalized_name = tool_name.removeprefix("tool_")
        if normalized_name == "create_calendar_event":
            schema = next(
                item for item in self.tool_schemas_for_request(question)
                if item["function"]["name"] == normalized_name
            )
            allowed = set(schema["function"]["parameters"]["properties"])
            filtered = {key: value for key, value in arguments.items() if key in allowed}
            if "startzeit" in filtered and str(filtered["startzeit"]).strip().casefold() in {
                "egal", "egal wann", "any", "anytime", "unwichtig", "keine", "keine uhrzeit", "",
            }:
                filtered["startzeit"] = ""
            return filtered
        if normalized_name != "create_todo":
            return arguments
        schema = next(
            item for item in self.tool_schemas_for_request(question)
            if item["function"]["name"] == "create_todo"
        )
        allowed = set(schema["function"]["parameters"]["properties"])
        return {key: value for key, value in arguments.items() if key in allowed}

    def execute_result(
        self, tool_name: str, params: Dict[str, Any], *, user_request: str | None = None
    ) -> dict[str, Any]:
        """Structured authoritative result for chat-agent orchestration."""
        normalized_name = tool_name.removeprefix("tool_")
        handlers = {
            "create_todo": self.tool_create_todo,
            "create_file": self.tool_create_file,
            "read_file": self.tool_read_file,
            "complete_todo": self.tool_complete_todo,
            "search_todos": self.tool_search_todos,
            "list_todos": self.tool_list_todos,
            "update_todo": self.tool_update_todo,
            "list_appointments": self.tool_list_appointments,
            "search_appointments": self.tool_search_appointments,
            "update_appointment": self.tool_update_appointment,
            "complete_appointment": self.tool_complete_appointment,
            "delete_todo": self.tool_delete_todo,
            "delete_appointment": self.tool_delete_appointment,
            "delete_note": self.tool_delete_note,
            "append_to_note": self.tool_append_to_note,
            "create_note": self.tool_create_note,
            "search_notes": self.tool_search_notes,
            "read_note": self.tool_read_note,
            "click": self.tool_click,
            "type": self.tool_type,
            "screenshot": self.tool_screenshot,
            "create_calendar_event": self.tool_create_calendar_event,
            "list_learning_plans": self.tool_list_learning_plans,
            "add_learning_steps": self.tool_add_learning_steps,
        }
        handler = handlers.get(normalized_name)
        error = None
        result = None
        hinweise: list[str] = []
        if handler is None:
            verfuegbar = ", ".join(sorted(handlers))
            error = {"type": "TOOL_UNAVAILABLE", "recoverable": True,
                     "message": f"Tool '{tool_name}' not found. Available tools: {verfuegbar}. "
                                "If the task does not need a tool, answer directly."}
        else:
            try:
                # Dieselbe Prüfung wie bei den Coding-Werkzeugen: aus dem Schema, das das Modell sieht.
                params = self._argumente_pruefen(normalized_name, params, hinweise)
                if normalized_name in _MIT_ANFRAGE:
                    # Die Anfrage des Nutzers entscheidet über Tage, Zieleinträge und Felder (E26 Paket 1b) – bei
                    # mehrstufigen Aufträgen der Wortlaut des Schritts, zu dem dieses Werkzeug gehört (Paket 3).
                    result = handler(**params, user_request=self._schritt_anfrage(user_request, normalized_name, params))
                else:
                    result = handler(**params)
                if isinstance(result, str) and result.startswith(("Error:", "Error executing", "Denied:")):
                    raise RuntimeError(result)
            except ToolArgumentError as exc:
                error = {"type": "INVALID_ARGUMENT", "message": str(exc), "recoverable": True,
                         "suggested_action": "korrigiere_argumente", "details": exc.details()}
            except Exception as exc:
                error_type = (
                    "NOT_SUPPORTED" if isinstance(exc, NotImplementedError) else    # E26 Paket 2: z. B. Serientermin verschieben
                    "INVALID_ARGUMENT" if isinstance(exc, (TypeError, ValueError)) else
                    "NOT_FOUND" if isinstance(exc, FileNotFoundError) else
                    "PERMISSION_DENIED" if isinstance(exc, PermissionError) else "EXECUTION_ERROR"
                )
                # Ungültige Werte oder nicht gefundene Ziele kann das Modell mit anderen Argumenten beheben.
                error = {"type": error_type, "message": str(exc), "recoverable": error_type in {"INVALID_ARGUMENT", "NOT_FOUND"}}
        antwort = {
            "success": error is None,
            "status": "success" if error is None else "failed",
            "tool": normalized_name,
            "arguments": params if isinstance(params, dict) else {},
            "result": result if error is None else None,
            "error": error,
        }
        if hinweise:
            antwort["hinweise"] = hinweise
        return antwort

    def _schritt_anfrage(self, anfrage: str | None, werkzeug: str, params: Any) -> str | None:
        """E26 Paket 3: Bei einem mehrstufigen Auftrag gilt für ein Werkzeug der Wortlaut SEINES Schritts – sonst nähme
        z. B. ein Termin am Freitag das „morgen“ eines anderen Schritts. Gehören mehrere Schritte zum selben Werkzeug,
        entscheidet, welcher Schritt den Zieleintrag (bzw. den Titel) nennt; ist das nicht eindeutig: die ganze Anfrage."""
        if not anfrage:
            return anfrage
        passend = [s for s in absicht.schritte(anfrage) if werkzeug in s.werkzeuge]
        if len(passend) == 1:
            return passend[0].text
        if len(passend) > 1:
            titel = self._zieltitel(params)
            genannt = [s for s in passend if titel and _ziel_genannt(titel, "", s.text)]
            if len(genannt) == 1:
                return genannt[0].text
        return anfrage

    def _zieltitel(self, params: Any) -> str | None:
        params = params if isinstance(params, dict) else {}
        try:
            if params.get("todo_id"):
                alle = [t for s in ("aktiv", "erledigt") for t in self.todo_service.get_all_todos(status=s)]
                return self._todo_finden(params["todo_id"], alle, "ToDo").titel
            if params.get("termin_id"):
                return self._termin_finden(params["termin_id"]).get("titel")
            if params.get("note_id"):
                return self._notiz_finden(params["note_id"]).titel
        except (FileNotFoundError, LookupError, ValueError):
            return None
        titel = params.get("titel")
        return titel if isinstance(titel, str) else None

    def _argumente_pruefen(self, name: str, params: Any, hinweise: list[str]) -> dict[str, Any]:
        definition = next(
            (schema["function"]["parameters"] for schema in self.tool_schemas() if schema["function"]["name"] == name), None,
        )
        if definition is None:
            return params if isinstance(params, dict) else {}
        definition = dict(definition)
        if name == "create_todo" and isinstance(params, dict) and params.get("todos") not in (None, "", [], "[]"):
            # Mehrere ToDos dürfen statt "titel" eine Liste "todos" tragen (so ruft auch die Direktausführung auf).
            definition["required"] = []
        geprueft = argumente_pruefen(name, definition, params)
        hinweise.extend(geprueft.hinweise)
        return geprueft.argumente

    # ==========================================================================
    # TODO TOOLS
    # ==========================================================================
    def tool_create_todo(
        self,
        titel: Optional[str] = None,
        beschreibung: str = "",
        prioritaet: str = "Mittel",
        datum: str = "",
        uhrzeit: str = "",
        kategorie: str = "",
        anzahl: int = 1,
        todos: Optional[List[str]] = None,
        erinnerung: str = "",
    ) -> str:
        if isinstance(anzahl, str) and anzahl.strip().isdigit():
            anzahl = int(anzahl.strip())
        # E26 Paket 4: Erinnerung wie im ToDo-Bereich („JJJJ-MM-TT HH:MM“, angezeigt, solange DLive läuft).
        erinnerung = str(erinnerung or "").strip()
        if erinnerung:
            try:
                datetime.strptime(erinnerung, "%Y-%m-%d %H:%M")
            except ValueError as exc:
                raise ValueError("erinnerung must be 'YYYY-MM-DD HH:MM' or empty") from exc
        if todos == [] or (isinstance(todos, str) and todos.strip() == "[]"):
            todos = None
        if todos is None and not _is_concrete_title(titel):
            raise ValueError("A non-empty, concrete titel is required to create a ToDo")
        # Grenze wie im Schema und in der Direktausführung (vorher 10 im Code, 20 im Schema).
        if isinstance(anzahl, bool) or not isinstance(anzahl, int) or not 1 <= anzahl <= 20:
            raise ValueError(f"anzahl must be an integer between 1 and 20 (received {anzahl!r})")
        if datum:
            try:
                if date.fromisoformat(datum).isoformat() != datum:
                    raise ValueError
            except ValueError as exc:
                raise ValueError("datum must be a valid YYYY-MM-DD date") from exc
        if not ist_gueltige_uhrzeit(uhrzeit):
            raise ValueError("uhrzeit must be a valid HH:MM time or empty")

        if todos is not None:
            if not isinstance(todos, list) or not all(isinstance(item, str) and item.strip() for item in todos):
                raise ValueError("todos must be a list of non-empty titles")
            if anzahl != 1 and anzahl != len(todos):
                raise ValueError("anzahl must match the number of provided todos")
            titel_liste = [item.strip() for item in todos]
        elif titel:
            titel_liste = [titel.strip()] if anzahl == 1 else [f"{titel.strip()} {index}" for index in range(1, anzahl + 1)]
        else:
            titel_liste = [f"Todo {index}" for index in range(1, anzahl + 1)]

        if not titel_liste or any(not _is_concrete_title(item) for item in titel_liste):
            raise ValueError("ToDo titles must not be empty")

        vorhandene_titel = {
            todo.titel.casefold()
            for status in ("aktiv", "erledigt")
            for todo in self.todo_service.get_all_todos(status=status)
        }
        erstellt = []
        for basis_titel in titel_liste:
            finaler_titel = basis_titel
            suffix = 2
            while finaler_titel.casefold() in vorhandene_titel:
                finaler_titel = f"{basis_titel} ({suffix})"
                suffix += 1
            todo_id = self.todo_service.add_todo(ToDoDTO(
                titel=finaler_titel,
                beschreibung=beschreibung,
                prioritaet=prioritaet,
                datum=datum,
                uhrzeit=uhrzeit,
                kategorie=kategorie,
                erinnerung=erinnerung,
            ))
            saved_todo = next((todo for todo in self.todo_service.get_all_todos(status="aktiv") if todo.id == todo_id), None)
            if (saved_todo is None or saved_todo.titel != finaler_titel or saved_todo.datum != datum
                    or saved_todo.uhrzeit != uhrzeit or saved_todo.kategorie != kategorie
                    or (erinnerung and (getattr(saved_todo, "erinnerung", "") or "") != erinnerung)):
                raise RuntimeError("ToDo insert could not be verified in the active ToDo store")
            vorhandene_titel.add(finaler_titel.casefold())
            erstellt.append(f"{finaler_titel} (ID: {todo_id})")
        return f"Created {len(erstellt)} ToDo(s): " + "; ".join(erstellt)

    def tool_create_file(self, datei_name: str, inhalt: Any) -> str:
        """Creates a new Word document on the user's Desktop without overwriting files."""
        datei_name = str(datei_name).strip()
        if not datei_name or Path(datei_name).name != datei_name or any(
            zeichen in datei_name for zeichen in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")
        ):
            raise ValueError("datei_name must be a plain filename")
        if Path(datei_name).suffix.casefold() != ".docx":
            raise ValueError("Only .docx Word documents can be created")

        if isinstance(inhalt, list):
            zeilen = [str(eintrag) for eintrag in inhalt]
        else:
            zeilen = str(inhalt).splitlines()
        if not zeilen or not any(zeile.strip() for zeile in zeilen):
            raise ValueError("Document content must not be empty")
        if sum(len(zeile) for zeile in zeilen) > 20000:
            raise ValueError("Document content is too long")

        desktop = Path.home() / "Desktop"
        desktop.mkdir(parents=True, exist_ok=True)
        ziel = desktop / datei_name
        if ziel.exists():
            raise FileExistsError(f"{ziel.name} already exists; no file was overwritten")

        word_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        content_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
        package_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
        office_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
        ET.register_namespace("w", word_ns)
        ET.register_namespace("ct", content_ns)
        ET.register_namespace("r", package_ns)

        def tag(namespace, name):
            return f"{{{namespace}}}{name}"

        content_types = ET.Element(tag(content_ns, "Types"))
        ET.SubElement(content_types, tag(content_ns, "Default"), Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
        ET.SubElement(content_types, tag(content_ns, "Default"), Extension="xml", ContentType="application/xml")
        ET.SubElement(content_types, tag(content_ns, "Override"), PartName="/word/document.xml", ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml")

        relationships = ET.Element(tag(package_ns, "Relationships"))
        ET.SubElement(relationships, tag(package_ns, "Relationship"), Id="rId1", Type=office_rel, Target="word/document.xml")

        document = ET.Element(tag(word_ns, "document"))
        body = ET.SubElement(document, tag(word_ns, "body"))
        for zeile in zeilen:
            paragraph = ET.SubElement(body, tag(word_ns, "p"))
            run = ET.SubElement(paragraph, tag(word_ns, "r"))
            text = ET.SubElement(run, tag(word_ns, "t"))
            text.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            text.text = zeile
        ET.SubElement(body, tag(word_ns, "sectPr"))

        with ziel.open("xb") as datei:
            with ZipFile(datei, "w", ZIP_DEFLATED) as dokument:
                dokument.writestr("[Content_Types].xml", ET.tostring(content_types, encoding="utf-8", xml_declaration=True))
                dokument.writestr("_rels/.rels", ET.tostring(relationships, encoding="utf-8", xml_declaration=True))
                dokument.writestr("word/document.xml", ET.tostring(document, encoding="utf-8", xml_declaration=True))
        try:
            with ZipFile(ziel, "r") as document:
                if "word/document.xml" not in document.namelist():
                    raise RuntimeError("Created Word document failed package verification")
        except BadZipFile as exc:
            raise RuntimeError("Created Word document is not a valid ZIP package") from exc
        if self.tool_read_file(datei_name) != "\n".join(zeilen):
            raise RuntimeError("Created Word document content failed read-back verification")
        return f"Created Word document: {ziel}"

    def tool_read_file(self, datei_name: str) -> str:
        datei_name = str(datei_name).strip()
        if not datei_name or Path(datei_name).name != datei_name or Path(datei_name).suffix.casefold() != ".docx":
            raise ValueError("datei_name must be a plain .docx filename")
        ziel = Path.home() / "Desktop" / datei_name
        if not ziel.is_file():
            raise FileNotFoundError(f"Word document {datei_name} was not found on the Desktop")
        word_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        try:
            with ZipFile(ziel, "r") as dokument:
                root = ET.fromstring(dokument.read("word/document.xml"))
        except (BadZipFile, KeyError, ET.ParseError) as exc:
            raise RuntimeError(f"Word document {datei_name} could not be read: {exc}") from exc
        return "\n".join(
            "".join(text.text or "" for text in paragraph.iter(f"{{{word_ns}}}t"))
            for paragraph in root.iter(f"{{{word_ns}}}p")
        )

    def _todo_finden(self, todo_id: Any, kandidaten_aus: list[ToDoDTO], art: str = "Active ToDo",
                     anfrage: str | None = None) -> ToDoDTO:
        """ToDo per ID (auch „id=…“) aus ``kandidaten_aus``; Rückfall nur bei GENAU EINEM ToDo mit genau diesem Titel
        (live 30.11.: Modelle übergaben den Titel statt der ID) – nie eine Teilübereinstimmung, denn danach wird
        geschrieben. Paket 1b: sonst das EINE ToDo, dessen ganzer Titel in der Anfrage des Nutzers steht.
        Sonst NOT_FOUND mit bis zu 3 Kandidaten samt ID."""
        schluessel = id_aus_angabe(todo_id)
        todo = next((t for t in kandidaten_aus if t.id == schluessel), None)
        if todo is not None:
            return todo
        titel = str(todo_id or "").strip().strip("\"'„“”").casefold()
        gleich = [t for t in kandidaten_aus if (t.titel or "").strip().casefold() == titel] if titel else []
        if len(gleich) == 1:
            return gleich[0]
        genannt = _in_anfrage_genannt(kandidaten_aus, anfrage, lambda t: t.titel) if not gleich else None
        if genannt is not None:
            return genannt
        # E26 Paket 1b: Kandidaten nur zu einem Suchbegriff mit echten Wörtern – ein leerer oder nichtssagender Begriff
        # („“, „ToDo“) passte auf ALLE Einträge, und das Modell griff live einen davon heraus (falsches ToDo geändert).
        kandidaten = gleich or ([
            t.objekt for t in wortweise_suchen(kandidaten_aus, str(todo_id or ""), titel=lambda t: t.titel or "",
                                               text=lambda t: t.beschreibung or "")[0][:3]
        ] if suchwoerter(str(todo_id or "")) else [])
        raise FileNotFoundError(
            f"{art} {_einzeilig(todo_id, 80)} was not found"
            + (" (several ToDos have this title)" if len(gleich) > 1 else "")
            + ". todo_id must be an id from the search_todos results"
            + ("; possible matches: " + "; ".join(f"id={t.id} title={_einzeilig(t.titel, 80)}" for t in kandidaten)
               if kandidaten else "; if no matching ToDo exists, tell the user instead of guessing ids")
            + "."
        )

    def tool_complete_todo(self, todo_id: str, user_request: str | None = None) -> dict[str, Any]:
        aktive = self.todo_service.get_all_todos(status="aktiv")
        schluessel = id_aus_angabe(todo_id)
        if not any(t.id == schluessel for t in aktive):
            erledigt = next((t for t in self.todo_service.get_all_todos(status="erledigt") if t.id == schluessel), None)
            if erledigt is not None:      # Zielzustand besteht schon – nichts geschrieben, ehrlich gemeldet
                _ziel_pruefen("ToDo", erledigt.titel, erledigt.id, user_request, "search_todos")
                return {"id": erledigt.id, "titel": erledigt.titel, "status": "erledigt", "bereits_erledigt": True}
        todo = self._todo_finden(todo_id, aktive, anfrage=user_request)
        _ziel_pruefen("ToDo", todo.titel, todo.id, user_request, "search_todos")
        self.todo_service.set_status(todo.id, "erledigt")
        if not any(t.id == todo.id for t in self.todo_service.get_all_todos(status="erledigt")):
            raise RuntimeError(f"Completion of ToDo {todo.id} could not be verified")
        return {"id": todo.id, "titel": todo.titel, "status": "erledigt", "bereits_erledigt": False}

    def tool_list_todos(self, status: str = "aktiv", bis_datum: str = "", user_request: str | None = None) -> dict[str, Any]:
        """E26 Paket 1 (J13): Übersicht mit IDs. ``text`` zeigt DLive bei reinen Übersichtsfragen unverändert an.
        Paket 1b: Nennt die Anfrage einen Tag oder Zeitraum („bis Freitag“, „diese Woche“), gilt dessen Ende als Grenze."""
        status = (status or "aktiv").strip().casefold()
        if status not in {"aktiv", "erledigt", "alle"}:
            raise ValueError("status must be aktiv, erledigt or alle")
        if user_request:
            status = _todo_status_aus_anfrage(user_request) or status     # die Anfrage entscheidet, sofern eindeutig
        genannt = anfragedatum.zeitraum(user_request, berlin_heute()) if user_request else None
        grenze = (genannt[1] if genannt is not None
                  else _datum_angabe(bis_datum, "bis_datum") if str(bis_datum or "").strip() else None)
        todos = [t for s in (("aktiv", "erledigt") if status == "alle" else (status,)) for t in self.todo_service.get_all_todos(status=s)]
        if grenze is not None:
            todos = [t for t in todos if t.datum and t.datum <= grenze.isoformat()]
        todos.sort(key=lambda t: (t.status != "aktiv", t.datum or "9999-99-99", t.uhrzeit or "", (t.titel or "").casefold()))
        eintraege = [{"id": t.id, "titel": t.titel, "status": t.status, "datum": t.datum or "", "uhrzeit": t.uhrzeit or "",
                      "prioritaet": t.prioritaet or "", "kategorie": t.kategorie or ""} for t in todos]
        return {"anzahl": len(eintraege), "eintraege": eintraege[:_UEBERSICHT_HOECHSTENS],
                "text": _todo_uebersicht_text(eintraege, status, grenze)}

    def tool_update_todo(
        self, todo_id: str, titel: str | None = None, beschreibung: str | None = None, datum: str | None = None,
        uhrzeit: str | None = None, prioritaet: str | None = None, kategorie: str | None = None,
        user_request: str | None = None,
    ) -> dict[str, Any]:
        """E26 Paket 1: vorhandenes ToDo ändern (nur genannte Felder); Ergebnis wird zurückgelesen und geprüft.
        Paket 1b: mit bekannter Anfrage nur das benannte ToDo und nur die verlangten Felder (siehe ``_ziel_pruefen``,
        ``_nur_verlangte_felder``); was schon so ist, wird nicht geschrieben."""
        alle = [t for s in ("aktiv", "erledigt") for t in self.todo_service.get_all_todos(status=s)]
        todo = self._todo_finden(todo_id, alle, "ToDo", user_request)
        _ziel_pruefen("ToDo", todo.titel, todo.id, user_request, "search_todos")
        werte, ignoriert = _nur_verlangte_felder({
            "titel": titel, "beschreibung": beschreibung, "datum": datum, "uhrzeit": uhrzeit, "prioritaet": prioritaet,
            "kategorie": kategorie,
        }, user_request)
        aenderungen: dict[str, Any] = {}
        if "titel" in werte:
            if not _is_concrete_title(werte["titel"]):
                raise ValueError("titel must not be empty")
            aenderungen["titel"] = str(werte["titel"]).strip()
        if "beschreibung" in werte:
            aenderungen["beschreibung"] = str(werte["beschreibung"])
        if "datum" in werte:
            aenderungen["datum"] = (_datum_angabe(werte["datum"], "datum").isoformat()
                                    if str(werte["datum"]).strip() else "")
        if "uhrzeit" in werte:
            if not ist_gueltige_uhrzeit(str(werte["uhrzeit"]).strip()):
                raise ValueError("uhrzeit must be a valid HH:MM time or empty")
            aenderungen["uhrzeit"] = str(werte["uhrzeit"]).strip()
        if "prioritaet" in werte:
            # Dieselben Werte wie die ToDo-Ansicht (Niedrig/Mittel/Hoch) – „hoch“ oder „high“ sortierte sie sonst falsch ein.
            stufe = _PRIORITAETEN.get(str(werte["prioritaet"]).strip().casefold())
            if stufe is None:
                raise ValueError("prioritaet must be Niedrig, Mittel, Hoch or empty")
            aenderungen["prioritaet"] = stufe
        if "kategorie" in werte:
            aenderungen["kategorie"] = str(werte["kategorie"]).strip()
        if not aenderungen:
            raise ValueError(
                "Name at least one field to change that the user asked for: titel, beschreibung, datum, uhrzeit, "
                "prioritaet or kategorie" + (f" (ignored, not requested or empty: {', '.join(ignoriert)})" if ignoriert else ""))
        unveraendert = {feld: wert for feld, wert in aenderungen.items() if (getattr(todo, feld) or "") == wert}
        aenderungen = {feld: wert for feld, wert in aenderungen.items() if feld not in unveraendert}
        if not aenderungen:      # Zielzustand besteht schon – nichts geschrieben, ehrlich gemeldet (wie complete_todo)
            return {"id": todo.id, "titel": todo.titel, "vorher_titel": todo.titel, "geaendert": {}, "unveraendert": True,
                    "text": _aenderung_text(todo.titel, unveraendert).replace(" geändert: ", " war bereits so: ", 1)
                    + " Nichts geändert."}
        self.todo_service.update_todo(todo.id, **aenderungen)
        neu = next((t for s in ("aktiv", "erledigt") for t in self.todo_service.get_all_todos(status=s) if t.id == todo.id), None)
        if neu is None or any(getattr(neu, feld) != wert for feld, wert in aenderungen.items()):
            raise RuntimeError(f"Update of ToDo {todo.id} could not be verified")
        ergebnis = {"id": todo.id, "titel": neu.titel, "vorher_titel": todo.titel, "geaendert": aenderungen,
                    "text": _aenderung_text(todo.titel, aenderungen)}
        if ignoriert:
            ergebnis["ignoriert"] = ignoriert       # vom Modell übergeben, aber nicht verlangt (oder leer)
        return ergebnis

    def tool_search_todos(self, query: str) -> str:
        # E20 P1 (J12): mit ID und Status, wortweise in Titel, Beschreibung und Kategorie – vorher nur Titel per
        # Teilstring, sodass complete_todo nie eine gültige ID bekommen konnte.
        todos = [todo for status in ("aktiv", "erledigt") for todo in self.todo_service.get_all_todos(status=status)]
        treffer, teilweise = wortweise_suchen(
            todos, query, titel=lambda t: t.titel or "", text=lambda t: f"{t.beschreibung or ''}\n{t.kategorie or ''}",
        )
        if not treffer:
            return "No matching ToDos found."

        def zeile(todo: ToDoDTO) -> str:
            faellig = " ".join(teil for teil in (todo.datum or "", todo.uhrzeit or "") if teil)
            return trefferzeile(todo.id, _einzeilig(todo.titel) or "(ohne Titel)", status=todo.status, due=faellig)

        return _suchergebnis(
            "ToDos", [zeile(t.objekt) for t in treffer], teilweise, treffer[0].gesamt, treffer[0].gefunden,
            "Use complete_todo with an id to mark an active ToDo as completed.",
        )

    def tool_create_calendar_event(
        self,
        titel: str,
        datum: str,
        startzeit: str = "",
        kategorie: str = "Termine",
        beschreibung: str = "",
        user_request: str | None = None,
    ) -> dict[str, Any]:
        if not _is_concrete_title(titel):
            raise ValueError("A non-empty, concrete titel is required for a calendar event")
        titel = titel.strip()
        genannter_titel = _extract_request_title(user_request, calendar=True) if user_request else None
        if genannter_titel and _is_concrete_title(genannter_titel):
            titel = genannter_titel        # E26 Paket 3: der vom Nutzer genannte Titel gilt (live: „Zahnarzt Termin“)
        date_source = user_request if user_request is not None else datum
        parsed_date = datum_aus_natuerlicher_angabe(date_source, heute=berlin_heute())
        if parsed_date is None and user_request is not None:
            # E26 Paket 3: „am Freitag“ mitten im Satz erkennt datum_aus_natuerlicher_angabe nicht – die eindeutige
            # Tagesangabe der Anfrage gilt trotzdem (vorher musste das Modell dann ein ISO-Datum liefern).
            parsed_date = anfragedatum.zieldatum(user_request, berlin_heute())
        if parsed_date is None:
            try:
                parsed_date = _datum_angabe(datum, "datum")      # ISO-Datum oder Wort („Freitag“) des Modells
            except (TypeError, ValueError) as exc:
                raise ValueError("Bitte ein Datum wie morgen, kommenden Montag oder JJJJ-MM-TT angeben") from exc
        today = berlin_heute()
        if parsed_date < today and not ausdruecklich_genanntes_datum(date_source, parsed_date):
            raise ValueError(f"Das Datum {parsed_date.isoformat()} liegt in der Vergangenheit und wurde nicht ausdrücklich angefragt")
        datum = parsed_date.isoformat()
        if not ist_gueltige_uhrzeit(startzeit):
            raise ValueError("startzeit must be a valid HH:MM time or empty")
        if kategorie not in KATEGORIE_FARBEN:
            raise ValueError(f"kategorie must be one of: {', '.join(KATEGORIE_FARBEN)}")
        event = {
            "titel": titel,
            "datum": datum,
            "startzeit": startzeit,
            "kategorie": kategorie,
            "farbe": KATEGORIE_FARBEN[kategorie],
            "beschreibung": beschreibung,
            "wiederholung": {"typ": "keine"},
        }
        self.calendar_manager.event_speichern(event)
        saved = next((
            item for _, item in self.calendar_manager.alle_events_roh()
            if item.get("id") == event.get("id")
        ), None)
        if saved is None or any(saved.get(key) != event[key] for key in ("titel", "datum", "startzeit", "kategorie", "farbe")):
            raise RuntimeError("Calendar event write could not be verified")
        return {
            "id": event["id"],
            "titel": titel,
            "datum": saved["datum"],
            "wochentag": wochentag_fuer_datum(date.fromisoformat(saved["datum"])),
            "startzeit": saved.get("startzeit", ""),
            "kategorie": saved["kategorie"],
        }

    def tool_list_appointments(self, von: str, bis: str = "", user_request: str | None = None) -> dict[str, Any]:
        """E26 Paket 1: Termine, fällige ToDos und Lernschritte eines Zeitraums (lesend, aus dem Kalender-Dienst).
        Vorher bekam „Welche Termine habe ich morgen?“ kein Werkzeug – das Modell antwortete ohne Daten.
        Paket 1b: Nennt die Anfrage einen Tag oder Zeitraum, gilt DIESER (live: llama3.2 fragte bei „morgen“ heute ab)."""
        genannt = anfragedatum.zeitraum(user_request, berlin_heute()) if user_request else None
        if genannt is not None:
            start, ende = genannt
        else:
            start = _datum_angabe(von, "von")
            ende = _datum_angabe(bis, "bis") if str(bis or "").strip() else start
        if ende < start:
            raise ValueError("bis must not be before von")
        if (ende - start).days > 62:
            raise ValueError("The range may cover at most 62 days")
        termine = self.calendar_manager.termine_im_zeitraum(start, ende)
        tage = []
        for tag in sorted(termine):
            eintraege = sorted(termine[tag], key=lambda e: (e.get("uhrzeit") or "99:99", str(e.get("titel") or "")))
            tage.append({"datum": tag.isoformat(), "eintraege": [
                {"titel": _ohne_symbol(e.get("titel")), "uhrzeit": e.get("uhrzeit") or "", "quelle": e.get("quelle") or "",
                 "kategorie": e.get("kategorie") or "",
                 "erledigt": e.get("quelle") == "kalender" and bool((e.get("roh") or {}).get("erledigt"))}
                for e in eintraege]})
        return {"von": start.isoformat(), "bis": ende.isoformat(), "tage": tage,
                "anzahl": sum(len(t["eintraege"]) for t in tage), "text": _termin_uebersicht_text(tage, start, ende)}

    # ==========================================================================
    # E26 Paket 2: Termine suchen und ändern, Einträge löschen
    # ==========================================================================
    # Vorher meldete Jarvis bei „Verschiebe den Termin Zahnarzt auf Freitag“ oder „Lösche das ToDo X“ ehrlich, dass kein
    # Werkzeug freigegeben ist. Löschen ist im Werkzeugregister KRITISCH: Im Programm fragt Jarvis jedes Mal vorher nach
    # (Bestätigungsdialog); ohne Bestätigung wird nichts gelöscht. Notizen kommen nur in den Papierkorb (wiederherstellbar).
    @staticmethod
    def _termine_suchen(query: str, events: list[dict[str, Any]]):
        return wortweise_suchen(
            events, query, titel=lambda e: str(e.get("titel") or ""),
            text=lambda e: f"{e.get('beschreibung') or ''}\n{e.get('ort') or ''}\n{e.get('kategorie') or ''}",
        )

    def _eigene_termine(self) -> list[dict[str, Any]]:
        termine = [e for _, e in self.calendar_manager.alle_events_roh() if isinstance(e, dict) and e.get("id")]
        return sorted(termine, key=lambda e: (str(e.get("datum") or ""), str(e.get("startzeit") or "")))

    def _termin_finden(self, termin_id: Any, anfrage: str | None = None) -> dict[str, Any]:
        """Eigener Kalendertermin per ID (auch „id=…“); Rückfall wie bei ToDos: GENAU EIN Termin mit genau diesem Titel,
        sonst der EINE, dessen ganzer Titel in der Anfrage steht. Sonst NOT_FOUND mit bis zu 3 Kandidaten."""
        termine = self._eigene_termine()
        schluessel = id_aus_angabe(termin_id)
        termin = next((e for e in termine if str(e.get("id")) == schluessel), None) if schluessel else None
        if termin is not None:
            return termin
        titel = str(termin_id or "").strip().strip("\"'„“”").casefold()
        gleich = [e for e in termine if str(e.get("titel") or "").strip().casefold() == titel] if titel else []
        if len(gleich) == 1:
            return gleich[0]
        genannt = _in_anfrage_genannt(termine, anfrage, lambda e: e.get("titel")) if not gleich else None
        if genannt is not None:
            return genannt
        kandidaten = gleich or ([t.objekt for t in self._termine_suchen(str(termin_id or ""), termine)[0][:3]]
                                if suchwoerter(str(termin_id or "")) else [])
        raise FileNotFoundError(
            f"Appointment {_einzeilig(termin_id, 80)} was not found"
            + (" (several appointments have this title)" if len(gleich) > 1 else "")
            + ". termin_id must be an id from the search_appointments results"
            + ("; possible matches: " + "; ".join(
                f"id={e.get('id')} title={_einzeilig(e.get('titel'), 80)} date={e.get('datum') or ''}" for e in kandidaten)
               if kandidaten else "; if no matching appointment exists, tell the user instead of guessing ids")
            + "."
        )

    def aktion_beschreiben(self, name: str, argumente: Any) -> str:
        """Text für den Bestätigungsdialog (tool_registry, E26 Paket 2): WAS passiert, in Worten – beim Löschen mit Titel
        und Datum des Eintrags statt nur seiner ID. Für alle anderen Werkzeuge die bisherige Werkzeugbeschreibung."""
        name = str(name or "").removeprefix("tool_")
        argumente = argumente if isinstance(argumente, dict) else {}
        try:
            if name == "delete_todo":
                alle = [t for s in ("aktiv", "erledigt") for t in self.todo_service.get_all_todos(status=s)]
                todo = self._todo_finden(argumente.get("todo_id"), alle, "ToDo")
                faellig = f", fällig {_datum_de(todo.datum)}" if todo.datum else ""
                return (f"ToDo „{todo.titel}“ ({todo.status}{faellig}) endgültig löschen. "
                        "Das lässt sich nicht rückgängig machen.")
            if name == "delete_appointment":
                termin = self._termin_finden(argumente.get("termin_id"))
                serie = (termin.get("wiederholung") or {}).get("typ", "keine") not in ("", "keine")
                wann = _datum_de(str(termin.get("datum") or "")) + (f" {termin['startzeit']}" if termin.get("startzeit") else "")
                return (f"Termin „{termin.get('titel') or 'Ohne Titel'}“ am {wann} löschen"
                        + (" – das ist ein Serientermin: die GANZE Serie wird gelöscht" if serie else "")
                        + ". Das lässt sich nicht rückgängig machen.")
            if name == "delete_note":
                note = self._notiz_finden(argumente.get("note_id"), "delete_note")
                return f"Notiz „{note.titel}“ in den Papierkorb verschieben (dort wiederherstellbar)."
        except (FileNotFoundError, LookupError, ValueError):
            return "Der genannte Eintrag wurde nicht gefunden – auch bei Bestätigung wird nichts gelöscht."
        return next((s["function"]["description"] for s in self.tool_schemas() if s["function"]["name"] == name), name)

    def tool_search_appointments(self, query: str) -> str:
        treffer, teilweise = self._termine_suchen(query, self._eigene_termine())
        if not treffer:
            return "No matching appointments found."

        def zeile(e: dict[str, Any]) -> str:
            serie = (e.get("wiederholung") or {}).get("typ", "keine")
            wann = " ".join(teil for teil in (str(e.get("datum") or ""), str(e.get("startzeit") or "")) if teil)
            return trefferzeile(str(e["id"]), _einzeilig(e.get("titel")) or "(ohne Titel)",
                                status="erledigt" if e.get("erledigt") else "", due=wann,
                                repeats="" if serie in ("", "keine") else str(serie))

        return _suchergebnis(
            "appointments", [zeile(t.objekt) for t in treffer], teilweise, treffer[0].gesamt, treffer[0].gefunden,
            "Use update_appointment or delete_appointment with an id.",
        )

    def tool_update_appointment(
        self, termin_id: str, titel: str | None = None, datum: str | None = None, startzeit: str | None = None,
        endzeit: str | None = None, ort: str | None = None, kategorie: str | None = None, beschreibung: str | None = None,
        user_request: str | None = None,
    ) -> dict[str, Any]:
        """Eigenen Termin ändern – nur der benannte Termin, nur die verlangten Felder; zurückgelesen und geprüft.
        Serientermine: Titel, Uhrzeit, Ort usw. gelten für die ganze Serie; ihr DATUM verschiebt Jarvis nicht (die ganze
        Serie würde wandern) – dafür ehrlich NOT_SUPPORTED."""
        termin = self._termin_finden(termin_id, user_request)
        _ziel_pruefen("Appointment", termin.get("titel"), termin.get("id"), user_request, "search_appointments")
        werte, ignoriert = _nur_verlangte_felder({
            "titel": titel, "datum": datum, "startzeit": startzeit, "endzeit": endzeit, "ort": ort, "kategorie": kategorie,
            "beschreibung": beschreibung,
        }, user_request)
        aenderungen: dict[str, Any] = {}
        if "titel" in werte:
            if not _is_concrete_title(werte["titel"]):
                raise ValueError("titel must not be empty")
            aenderungen["titel"] = str(werte["titel"]).strip()
        if "datum" in werte:
            if not str(werte["datum"]).strip():
                raise ValueError("An appointment needs a date; datum must not be empty")
            neu = _datum_angabe(werte["datum"], "datum")
            if neu < berlin_heute() and not ausdruecklich_genanntes_datum(user_request or str(werte["datum"]), neu):
                raise ValueError(f"Das Datum {neu.isoformat()} liegt in der Vergangenheit und wurde nicht ausdrücklich angefragt")
            aenderungen["datum"] = neu.isoformat()
        for feld in ("startzeit", "endzeit"):
            if feld in werte:
                wert = str(werte[feld]).strip()
                if not ist_gueltige_uhrzeit(wert):
                    raise ValueError(f"{feld} must be a valid HH:MM time or empty")
                aenderungen[feld] = wert
        beginn = aenderungen.get("startzeit", termin.get("startzeit") or "")
        schluss = aenderungen.get("endzeit", termin.get("endzeit") or "")
        if beginn and schluss and schluss < beginn:
            raise ValueError("endzeit must not be before startzeit")
        if "ort" in werte:
            aenderungen["ort"] = str(werte["ort"]).strip()
        if "kategorie" in werte:
            if werte["kategorie"] not in KATEGORIE_FARBEN:
                raise ValueError(f"kategorie must be one of: {', '.join(KATEGORIE_FARBEN)}")
            aenderungen["kategorie"] = werte["kategorie"]
        if "beschreibung" in werte:
            aenderungen["beschreibung"] = str(werte["beschreibung"])
        if not aenderungen:
            raise ValueError(
                "Name at least one field to change that the user asked for: titel, datum, startzeit, endzeit, ort, "
                "kategorie or beschreibung" + (f" (ignored, not requested or empty: {', '.join(ignoriert)})" if ignoriert else ""))
        serie = (termin.get("wiederholung") or {}).get("typ", "keine") not in ("", "keine")
        alt_titel = str(termin.get("titel") or "Ohne Titel")
        unveraendert = {feld: wert for feld, wert in aenderungen.items() if (termin.get(feld) or "") == wert}
        aenderungen = {feld: wert for feld, wert in aenderungen.items() if feld not in unveraendert}
        if not aenderungen:
            return {"id": termin["id"], "titel": alt_titel, "geaendert": {}, "unveraendert": True, "serie": serie,
                    "text": _termin_aenderung_text(alt_titel, unveraendert, serie).replace(" geändert: ", " war bereits so: ", 1)
                    + " Nichts geändert."}
        if serie and "datum" in aenderungen:
            raise NotImplementedError(
                "This appointment repeats (series); Jarvis does not move the date of a whole series. Nothing was "
                "changed – tell the user to change it in the DLive calendar.")
        neu_termin = {**termin, **aenderungen}
        if "kategorie" in aenderungen:
            neu_termin["farbe"] = KATEGORIE_FARBEN[aenderungen["kategorie"]]
        self.calendar_manager.event_speichern(neu_termin)
        gespeichert = next((e for e in self._eigene_termine() if e.get("id") == termin["id"]), None)
        if gespeichert is None or any(gespeichert.get(feld) != wert for feld, wert in aenderungen.items()):
            raise RuntimeError(f"Update of appointment {termin['id']} could not be verified")
        ergebnis = {"id": termin["id"], "titel": gespeichert.get("titel"), "vorher_titel": alt_titel,
                    "geaendert": aenderungen, "serie": serie, "text": _termin_aenderung_text(alt_titel, aenderungen, serie)}
        if ignoriert:
            ergebnis["ignoriert"] = ignoriert
        return ergebnis

    def tool_complete_appointment(self, termin_id: str, user_request: str | None = None) -> dict[str, Any]:
        """Phase 0 (10.12.2026): EINEN benannten eigenen Termin als erledigt markieren („Markiere diesen Termin als
        erledigt“). Vorher hatten Termine keinen Erledigt-Status. Serientermine nicht (sonst wäre jede Wiederholung
        erledigt) – ehrlich NOT_SUPPORTED. Zurückgelesen und geprüft; der Kalender zeigt erledigte Termine mit ✔, im
        Termin-Editor lässt sich das Häkchen wieder entfernen."""
        termin = self._termin_finden(termin_id, user_request)
        _ziel_pruefen("Appointment", termin.get("titel"), termin.get("id"), user_request, "search_appointments")
        titel = str(termin.get("titel") or "Ohne Titel")
        wann = _datum_de(str(termin.get("datum") or "")) + (f" {termin['startzeit']}" if termin.get("startzeit") else "")
        if termin.get("erledigt"):
            return {"id": termin["id"], "titel": titel, "erledigt": True, "bereits_erledigt": True,
                    "text": f"Der Termin „{titel}“ ({wann}) war bereits als erledigt markiert – nichts geändert."}
        if (termin.get("wiederholung") or {}).get("typ", "keine") not in ("", "keine"):
            raise NotImplementedError(
                "This appointment repeats (series); marking it done would mark every repetition. Nothing was changed – "
                "tell the user that series appointments cannot be marked as done.")
        self.calendar_manager.event_speichern(
            {**termin, "erledigt": True, "erledigt_am": berlin_now().strftime("%Y-%m-%d %H:%M")})
        gespeichert = next((e for e in self._eigene_termine() if e.get("id") == termin["id"]), None)
        if gespeichert is None or gespeichert.get("erledigt") is not True:
            raise RuntimeError(f"Completion of appointment {termin['id']} could not be verified")
        return {"id": termin["id"], "titel": titel, "erledigt": True,
                "text": f"Termin „{titel}“ ({wann}) als erledigt markiert."}

    def tool_delete_todo(self, todo_id: str, user_request: str | None = None) -> dict[str, Any]:
        """EIN benanntes ToDo endgültig löschen (im Programm nur nach Bestätigung); geprüft, dass es weg ist."""
        alle = [t for s in ("aktiv", "erledigt") for t in self.todo_service.get_all_todos(status=s)]
        todo = self._todo_finden(todo_id, alle, "ToDo", user_request)
        _ziel_pruefen("ToDo", todo.titel, todo.id, user_request, "search_todos")
        self.todo_service.delete_todo(todo.id)
        if any(t.id == todo.id for s in ("aktiv", "erledigt") for t in self.todo_service.get_all_todos(status=s)):
            raise RuntimeError(f"Deletion of ToDo {todo.id} could not be verified")
        return {"id": todo.id, "titel": todo.titel, "text": f"ToDo „{todo.titel}“ gelöscht."}

    def tool_delete_appointment(self, termin_id: str, user_request: str | None = None) -> dict[str, Any]:
        """EINEN benannten eigenen Termin löschen (im Programm nur nach Bestätigung); bei einer Serie die ganze Serie –
        das sagt die Bestätigung ausdrücklich. Geprüft, dass er weg ist."""
        termin = self._termin_finden(termin_id, user_request)
        _ziel_pruefen("Appointment", termin.get("titel"), termin.get("id"), user_request, "search_appointments")
        serie = (termin.get("wiederholung") or {}).get("typ", "keine") not in ("", "keine")
        self.calendar_manager.event_loeschen(termin)
        if any(e.get("id") == termin["id"] for e in self._eigene_termine()):
            raise RuntimeError(f"Deletion of appointment {termin['id']} could not be verified")
        wann = _datum_de(str(termin.get("datum") or "")) + (f" {termin['startzeit']}" if termin.get("startzeit") else "")
        titel = str(termin.get("titel") or "Ohne Titel")
        return {"id": termin["id"], "titel": titel, "serie": serie,
                "text": f"Termin „{titel}“ ({'ganze Serie ab ' if serie else ''}{wann}) gelöscht."}

    def tool_delete_note(self, note_id: str, user_request: str | None = None) -> dict[str, Any]:
        """EINE benannte Notiz in den Papierkorb (wiederherstellbar; im Programm nur nach Bestätigung); geprüft."""
        note = self._notiz_finden(note_id, "delete_note", user_request)
        _ziel_pruefen("Note", note.titel, note.id, user_request, "search_notes")
        self.note_service.in_papierkorb(note.id)
        geprueft = self.note_service.get_note(note.id)
        if geprueft is None or not geprueft.im_papierkorb:
            raise RuntimeError(f"Moving note {note.id} to the trash could not be verified")
        return {"id": note.id, "titel": note.titel,
                "text": f"Notiz „{note.titel}“ in den Papierkorb verschoben – dort kannst du sie wiederherstellen."}

    def tool_list_learning_plans(self) -> list[dict[str, Any]]:
        return self.learning_plan_service.list_plans()

    def tool_add_learning_steps(self, plan_id: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
        return self.learning_plan_service.add_steps(plan_id, steps)

    # ==========================================================================
    # NOTE TOOLS
    # ==========================================================================
    def tool_create_note(self, titel: str, inhalt: str, ordner: str = "Allgemein") -> str:
        note = NoteDTO(titel=titel, inhalt=inhalt, ordner=ordner)
        note_id = self.note_service.add_note(note)
        saved_note = next((item for item in self.note_service.get_all_notes() if item.id == note_id), None)
        if saved_note is None or (saved_note.titel, saved_note.inhalt, saved_note.ordner) != (titel, inhalt, ordner):
            raise RuntimeError("Note insert could not be verified in the note store")
        return f"Successfully created note: {titel} (ID: {note_id})"

    def tool_search_notes(self, query: str) -> str:
        # E20 P1 (J11): Jeder Treffer nennt seine ID – vorher nur Titel, mit denen read_note nie gelingen konnte.
        treffer, teilweise = self.note_service.notizen_suchen(query)
        if not treffer:
            return "No matching notes found."
        return _suchergebnis(
            "notes", [trefferzeile(t.objekt.id, _einzeilig(t.objekt.titel) or "(ohne Titel)") for t in treffer],
            teilweise, treffer[0].gesamt, treffer[0].gefunden,
            "Use read_note with an id to read a note's content."
            + (" Check that it is the note the user meant." if teilweise else ""),
        )

    def _notiz_finden(self, note_id: Any, werkzeug: str = "read_note", anfrage: str | None = None) -> NoteDTO:
        """Notiz per ID (auch „id=…“), ohne Papierkorb. Rückfall: Modelle übergeben oft den Titel statt der ID
        (live 16.–22.11.) – gilt nur bei GENAU EINER Notiz mit genau diesem Titel; bei mehreren werden die IDs genannt.
        Paket 1b: sonst die EINE Notiz, deren ganzer Titel in ``anfrage`` steht (nur für Schreibwerkzeuge übergeben)."""
        roh = str(note_id or "").strip()
        schluessel = id_aus_angabe(roh)
        note = self.note_service.get_note(schluessel) if schluessel else None
        if note is not None and note.im_papierkorb:
            note = None
        if note is None and roh:
            titel = roh.strip("\"'„“”").casefold()
            gleich = [n for n in self.note_service.get_all_notes() if n.titel.strip().casefold() == titel]
            if len(gleich) > 1:
                raise FileNotFoundError(
                    f"Several notes are titled '{_einzeilig(roh, 80)}'. Use {werkzeug} with one of these ids: "
                    + ", ".join(n.id for n in gleich)
                )
            note = gleich[0] if gleich else None
        if note is None and anfrage:
            note = _in_anfrage_genannt(self.note_service.get_all_notes(), anfrage, lambda n: n.titel)
        if note is None:
            # E26 Paket 1b: Kandidaten nur zu echten Suchwörtern (ein nichtssagender Begriff passte auf alle Notizen).
            kandidaten = [t.objekt for t in self.note_service.notizen_suchen(roh)[0][:3]] if suchwoerter(roh) else []
            raise FileNotFoundError(
                f"Note {_einzeilig(roh, 80)} was not found. note_id must be an id from the search_notes results"
                + ("; possible matches: " + "; ".join(f"id={n.id} title={_einzeilig(n.titel, 80)}" for n in kandidaten)
                   if kandidaten else "; if the search found no matching note, tell the user that no matching note "
                   "exists instead of guessing ids")
                + "."
            )
        return note

    def tool_read_note(self, note_id: str) -> str:
        return self._notiz_finden(note_id).inhalt

    def tool_append_to_note(self, note_id: str, text: str, user_request: str | None = None) -> dict[str, Any]:
        """E26 Paket 1: Text an eine vorhandene Notiz anhängen (vorher legte „Füge meiner Notiz … hinzu“ eine NEUE Notiz
        an). Nur anhängen, nie überschreiben; Ergebnis wird zurückgelesen und geprüft. Paket 1b: nur an eine Notiz, die
        der AUFTRAGSTEIL der Anfrage benennt (der angehängte Text nach „: “ zählt dafür nicht); steht der Text nach „: “
        in der Anfrage, wird GENAU dieser angehängt."""
        zusatz = _anhang_aus_anfrage(user_request) or str(text or "").strip()
        if not zusatz:
            raise ValueError("text must not be empty")
        auftrag = absicht.auftragsteil(absicht.normalisieren(user_request)) if user_request is not None else None
        note = self._notiz_finden(note_id, "append_to_note", auftrag)
        _ziel_pruefen("Note", note.titel, note.id, auftrag, "search_notes")
        neu = f"{note.inhalt.rstrip()}\n\n{zusatz}" if note.inhalt.strip() else zusatz
        self.note_service.update_note(note.id, inhalt=neu)
        geprueft = self.note_service.get_note(note.id)
        if geprueft is None or geprueft.inhalt != neu:
            raise RuntimeError(f"Update of note {note.id} could not be verified")
        return {"id": note.id, "titel": note.titel, "angehaengte_zeichen": len(zusatz), "zeichen_gesamt": len(neu),
                "text": f"An die Notiz „{note.titel}“ angehängt ({len(zusatz)} Zeichen): „{_einzeilig(zusatz, 80)}“"}

    # ==========================================================================
    # DESKTOP TOOLS (Proxied to DesktopController)
    # ==========================================================================
    def tool_click(self, x: int, y: int) -> str:
        self.desktop.click(x, y)
        return f"Clicked at {x}, {y}"

    def tool_type(self, text: str) -> str:
        self.desktop.type_text(text)
        return f"Typed: {text}"

    def tool_screenshot(self) -> str:
        path = self.desktop.take_screenshot()
        return f"Screenshot taken: {path}"
