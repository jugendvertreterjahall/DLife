"""DLive-Absichten zu ToDos, Terminen und Notizen – EINE Erkennung für Werkzeug-Routing und Aufgabenklassifikation.

E26 Paket 1: Das Routing (``DLiveInternalTools.tool_schemas_for_request``) und die Klassifikation (``klassifiziere``)
müssen dieselbe Absicht sehen. Sonst bekäme z. B. eine Übersichtsfrage Werkzeuge, liefe aber als Wissensfrage ohne
Ergebnisprüfung – oder eine Bearbeitung liefe mit den Abschlussregeln einer Suche. Alle Prüfungen arbeiten auf dem Text
aus ``normalisieren`` (klein, ohne Satzzeichen außer „:“ und „-“).

Bewusst nur ausdrückliche Signale: Was hier nicht erkannt wird, läuft wie bisher (Anlegen, Suche, Wissensfrage)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_TODO = re.compile(r"\b(?:todos?|to[\s-]?dos?)\b")
# E26 Paket 2: auch zusammengesetzte Wörter („Zahnarzttermin“, „Arzttermine“) – vorher bekamen sie kein Werkzeug.
_TERMIN = re.compile(r"\b(?:kalender(?:[\s-]?eintr(?:a|ä|ae)g\w*)?|\w*termin(?:e|s)?)\b")
_NOTIZ = re.compile(r"\bnotiz(?:en)?\b")
_VERNEINT = re.compile(r"\b(?:nicht|nichts|kein\w*|niemals)\b")
# Verneinung VOR dem Gegenstand („zeig mir keine Termine“) – „Welche ToDos sind noch nicht erledigt?“ bleibt eine Abfrage.
_VERNEINTER_GEGENSTAND = re.compile(
    r"\b(?:kein\w*|nicht|niemals|nie|ohne)\b.{0,40}\b(?:todos?|to[\s-]?dos?|termin\w*|kalender\w*)\b"
)
_ANLEGEN = re.compile(
    r"\b(?:erstell\w*|anleg\w*|leg\w*(?:\s+[\w-]+){0,8}\s+an|trag\w*(?:\s+[\w-]+){0,8}\s+ein|eintrag\w*|neue[nrs]?"
    r"|create|add)\b"
)
# ToDo erledigen (E20 P1, J12): nur auf ausdrückliche Aufforderung; ein Anlege-Auftrag im Satz verhindert es.
_ERLEDIGEN = re.compile(
    r"\b(?:als\s+(?:erledigt|fertig|done|completed?)|abhak\w*|hak\w*(?:\s+[\w-]+){0,8}\s+ab|erledige"
    r"|(?:markier\w*|setz\w*|stell\w*)(?:\s+[\w-]+){0,8}\s+(?:auf\s+)?(?:erledigt|fertig|done)"
    r"|mark(?:\s+[\w-]+){0,8}\s+as\s+(?:done|completed?)|complete\s+(?:the\s+|my\s+)?todo)\b"
)
_ERLEDIGEN_SPERRE = re.compile(
    r"\b(?:erstell\w*|anleg\w*|leg\w*(?:\s+[\w-]+){0,8}\s+an|trag\w*|eintrag\w*|hinzufueg\w*|hinzufüg\w*|create|add)\b"
)
# ToDo ändern: Datum/Uhrzeit verschieben, umbenennen, Priorität oder Kategorie setzen („… auf erledigt“ ist Erledigen).
_FELD = (r"(?:datum|uhrzeit|zeit|priorität|prioritaet|prio|kategorie|beschreibung|titel|fälligkeit\w*|faelligkeit\w*"
         r"|frist|ort|erinnerung)")
_AENDERN = re.compile(
    r"\b(?:änder\w*|aender\w*|verschieb\w*|verleg\w*|umbenenn\w*|benenn\w*(?:\s+[\w-]+){0,8}\s+um|priorisier\w*"
    r"|(?:setz\w*|stell\w*)(?:\s+[\w-]+){0,8}\s+(?:auf|als)\s+(?!erledigt\b|fertig\b|done\b)\w+"
    r"|(?:füg\w*|fueg\w*|ergänz\w*|ergaenz\w*)\s+(?:dem|zum|meinem)\s+(?:to-?do|todo)\b"
    # E26 Paket 2: „Entferne das Datum vom ToDo X“ ändert ein Feld – das ist kein Löschen des Eintrags.
    rf"|(?:entfern\w*|lösch\w*|loesch\w*|streich\w*)(?:\s+\w+){{0,3}}\s+{_FELD})\b"
)
# E26 Paket 2: Löschen – das Verb wirkt UNMITTELBAR auf den Eintrag („Lösche das ToDo X“, „Entferne meinen
# Zahnarzttermin“, „Die Notiz X löschen“). „Entferne den Satz Y aus meiner Notiz“ oder „Lösche das Datum vom ToDo“
# sind keine Löschaufträge für den ganzen Eintrag.
_LOESCH_VERB = r"(?:lösch\w*|loesch\w*|entfern\w*|streich\w*|delete|remove)"
_BEGLEITWORT = r"(?:bitte|mal|doch|auch|noch|das|den|die|dem|der|des|ein\w*|mein\w*|dein\w*|unser\w*|erledigt\w*|alt\w*|offen\w*|alle\w*|sämtlich\w*|saemtlich\w*)"
_GEGENSTAND = r"(?:to-?dos?|todos?|\w*termin(?:e|s)?|kalender(?:[\s-]?eintr(?:a|ä|ae)g\w*)?|notiz(?:en)?)"
_LOESCHEN = re.compile(
    rf"\b{_LOESCH_VERB}(?:\s+{_BEGLEITWORT})*\s+{_GEGENSTAND}\b"
    rf"|\b{_GEGENSTAND}\b(?:\s+(?!aus\b|von\b|vom\b|im\b|in\b|{_FELD}\b)\S+){{0,6}}?\s+(?:löschen|loeschen|entfernen|streichen)\b"
)
_MASSE = re.compile(r"\b(?:alle\w*|sämtlich\w*|saemtlich\w*|jede[nrs]?)\b")
_ANHAENGEN_VERB = re.compile(r"\b(?:füg\w*|fueg\w*|ergänz\w*|ergaenz\w*|häng\w*|haeng\w*)\b")
_ANHAENGEN_ZIEL = re.compile(r"\b(?:meiner|meine[mn]?|zur|in\s+die|der|die|an\s+die|dieser|diese)\s+(?:\w+\s+)?notiz\w*")
_NEUE_NOTIZ = re.compile(r"\bneue[nrs]?\s+notiz")
_UEBERSICHT = re.compile(
    r"\b(?:welche\w*|was|wann|wie\s*viele|zeig\w*|liste\w*|auflist\w*|übersicht|uebersicht|öffne\w*|oeffne\w*"
    r"|habe?\s+ich|hab\s+ich|gibt\s+es|steht|stehen|offen\w*|anstehend\w*|fällig\w*|faellig\w*)\b"
)
# Bezug auf die EIGENEN Einträge – ohne ihn ist „Was ist ein Termin?“ eine Wissensfrage und keine Abfrage. „Welche
# ToDos …“ / „Wie viele Termine …“ (Mehrzahl) meint die eigenen Einträge.
_EIGENE_EINTRAEGE = re.compile(
    r"\b(?:(?:welche\w*|wie\s*viele)\s+(?:\w+\s+)?(?:todos|to-?dos|termine)"
    r"|mein\w*|habe?\s+ich|hab\s+ich|ich\s+(?:habe|hab)|muss\s+ich|gibt\s+es|alle[nms]?|steht|stehen|offen\w*"
    r"|anstehend\w*|fällig\w*|faellig\w*|erledigt\w*|heute|morgen|übermorgen|uebermorgen|woche|wochenende|monat"
    r"|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|nächste\w*|naechste\w*|kommende\w*"
    r"|\d{4}-\d{2}-\d{2})\b"
)
# „Was steht morgen an?“, „Was habe ich am Freitag vor?“ – nicht „Was steht an der Tafel?“.
_ZEITFRAGE = re.compile(
    r"\bwas\s+(?:steht|stehen|habe\s+ich|hab\s+ich)\b(?:\s+\w+){0,6}?\s+(?:an|vor|geplant)\b"
    r"(?!\s+(?:der|die|das|dem|den|des|einer|einem|einen|eine)\b)"
)


def normalisieren(text: str) -> str:
    """Klein (casefold), Satzzeichen außer „:“ und „-“ entfernt, Leerraum vereinheitlicht – wie bisher im Routing."""
    return " ".join(re.sub(r"[^\w\s:-]", "", (text or "").casefold()).split())


def auftragsteil(normalisiert: str) -> str:
    """Teil vor „: “ – bei „Füge meiner Notiz X hinzu: <Text>“ ist der Rest Inhalt, kein Auftrag (18:00 trennt nicht)."""
    return re.split(r":(?:\s|$)", normalisiert, maxsplit=1)[0]


def todo_bezug(normalisiert: str) -> bool:
    return bool(_TODO.search(normalisiert))


def termin_bezug(normalisiert: str) -> bool:
    return bool(_TERMIN.search(normalisiert))


def todo_erledigen(normalisiert: str) -> bool:
    """„Hake das ToDo X ab“, „Markiere das ToDo X als erledigt“ – jedes „nicht“ und jeder Anlege-Auftrag verhindert es."""
    return (todo_bezug(normalisiert) and not _VERNEINT.search(normalisiert)
            and not _ERLEDIGEN_SPERRE.search(normalisiert) and bool(_ERLEDIGEN.search(normalisiert)))


def erster_gegenstand(normalisiert: str) -> str | None:
    """Welcher Eintragsart gilt der Auftrag – der zuerst genannten („Verschiebe den Termin ToDo-Review“ → termin)?"""
    kopf = auftragsteil(normalisiert)
    treffer = [(m.start(), art) for art, muster in (("todo", _TODO), ("termin", _TERMIN), ("notiz", _NOTIZ))
               if (m := muster.search(kopf))]
    return min(treffer)[1] if treffer else None


def todo_aendern(normalisiert: str) -> bool:
    """„Verschiebe das ToDo X auf Freitag“, „Benenne das ToDo X in Y um“, „Setze die Priorität von X auf hoch“."""
    return (todo_bezug(normalisiert) and erster_gegenstand(normalisiert) == "todo"
            and not _VERNEINT.search(normalisiert) and not _ANLEGEN.search(normalisiert)
            and bool(_AENDERN.search(normalisiert)) and loeschen(normalisiert) is None)


def termin_erledigen(normalisiert: str) -> bool:
    """Phase 0 (10.12.2026): „Markiere den Termin X als erledigt“ – wie beim ToDo nur ausdrücklich; der zuerst genannte
    Gegenstand entscheidet („Markiere den Termin ToDo-Review als erledigt“ ist ein Termin)."""
    return (erster_gegenstand(normalisiert) == "termin" and not _VERNEINT.search(normalisiert)
            and not _ERLEDIGEN_SPERRE.search(normalisiert) and bool(_ERLEDIGEN.search(normalisiert))
            and loeschen(normalisiert) is None)


def termin_aendern(normalisiert: str) -> bool:
    """E26 Paket 2: „Verschiebe den Termin Zahnarzt auf Freitag“, „Ändere die Uhrzeit meines Zahnarzttermins …“."""
    return (erster_gegenstand(normalisiert) == "termin" and not _VERNEINT.search(normalisiert)
            and not _ANLEGEN.search(normalisiert) and bool(_AENDERN.search(normalisiert))
            and loeschen(normalisiert) is None)


def loeschen(normalisiert: str) -> str | None:
    """E26 Paket 2: Löschauftrag für EINEN Eintrag → "todo" | "termin" | "notiz"; sonst None.

    Nur ausdrücklich („Lösche das ToDo X“); jedes „nicht“/„kein“ und jeder Anlege-Auftrag verhindert es. Für den ganzen
    Eintrag, nicht für ein Feld („Lösche das Datum vom ToDo X“ ist eine Änderung)."""
    kopf = auftragsteil(normalisiert)
    if not _LOESCHEN.search(kopf) or _VERNEINT.search(kopf) or _ANLEGEN.search(kopf):
        return None
    if re.search(rf"\b{_LOESCH_VERB}(?:\s+\w+){{0,3}}\s+{_FELD}\b", kopf):
        return None
    return erster_gegenstand(kopf)


def massenloeschung(normalisiert: str) -> bool:
    """„Lösche alle erledigten ToDos“ – Jarvis löscht nur einzelne, benannte Einträge (jeweils mit Bestätigung)."""
    return loeschen(normalisiert) is not None and bool(_MASSE.search(auftragsteil(normalisiert)))


def notiz_anhaengen(normalisiert: str) -> bool:
    """„Füge meiner Notiz X hinzu: …“, „Ergänze die Notiz X um …“ – nur der Auftragsteil zählt, nie der angehängte Text."""
    kopf = auftragsteil(normalisiert)
    return (bool(_ANHAENGEN_VERB.search(kopf) and _ANHAENGEN_ZIEL.search(kopf))
            and not _VERNEINT.search(kopf) and not _NEUE_NOTIZ.search(kopf) and loeschen(normalisiert) is None)


def bearbeitung(normalisiert: str) -> bool:
    """Vorhandene Einträge ändern: ToDo erledigen oder ändern, Termin ändern, Text an eine Notiz anhängen, einen Eintrag
    löschen (E26 Paket 2)."""
    return (todo_erledigen(normalisiert) or todo_aendern(normalisiert) or termin_aendern(normalisiert)
            or termin_erledigen(normalisiert) or notiz_anhaengen(normalisiert) or loeschen(normalisiert) is not None)


def uebersicht(normalisiert: str) -> tuple[bool, bool]:
    """Übersichtsfrage zu EIGENEN Einträgen → (ToDos gefragt, Termine gefragt); sonst (False, False).

    Keine Übersicht: Anlegen, Bearbeiten, verneinter Gegenstand oder kein Bezug auf eigene Einträge."""
    if (not _UEBERSICHT.search(normalisiert) or not _EIGENE_EINTRAEGE.search(normalisiert)
            or _ANLEGEN.search(normalisiert) or _VERNEINTER_GEGENSTAND.search(normalisiert) or bearbeitung(normalisiert)):
        return False, False
    return todo_bezug(normalisiert), termin_bezug(normalisiert) or bool(_ZEITFRAGE.search(normalisiert))


# ------------------------------------------------------------------ E26 Paket 3: mehrstufige DLive-Aufträge
# Vorher bot das Routing nur die Werkzeuge EINER erkannten Absicht an, und der Chat endete nach dem ersten erfolgreichen
# Schreibwerkzeug: „Lege ein ToDo A an und trage einen Termin B ein“ meldete „erledigt“, obwohl der Termin fehlte.
# Jetzt wird die Anfrage in Schritte zerlegt – aber nur, wenn JEDER Teil für sich eine erkannte DLive-Absicht ist
# (sonst bleibt alles wie bisher) und mindestens ein Teil etwas in DLive ändert.
@dataclass(frozen=True, slots=True)
class Schritt:
    text: str                       # Wortlaut des Teils – gilt als Anfrage für die Werkzeuge dieses Schritts
    art: str                        # z. B. todo_anlegen, termin_aendern, notiz_lesen, termine_uebersicht
    werkzeuge: tuple[str, ...]      # angebotene Werkzeuge
    ziel: tuple[str, ...]           # Erfolg eines dieser Werkzeuge erfüllt den Schritt
    schreibt: bool


HOECHSTENS_SCHRITTE = 4
# Trenner: Satzende (nicht nach einer Ziffer: „am 12.12. um …“), „, dann/danach …“, „ und (dann …) “. Zitate und alles
# nach dem ersten „: “ (Inhalt, z. B. der anzuhängende Text) werden nie zerlegt.
_TRENNER = re.compile(
    r"(?<!\d)[.!?;]\s+|,\s*(?:und\s+)?(?=(?:dann|danach|anschließend|anschliessend|außerdem|ausserdem)\s)|\s+und\s+",
    re.IGNORECASE,
)
_ZITAT = re.compile(r"[„\"“‚][^„\"“”‚‘]*[“\"”‘]")
_GEGENSTAND_WORT = re.compile(r"\b(?:to-?dos?|todos?|\w*termin(?:e|s)?|kalender\w*|notiz(?:en)?)\b")
_NOTIZ_LESEN = re.compile(
    r"\b(?:lies|lese\w*|öffne\w*|oeffne\w*|schau\w*)\b(?:\s+\S+){0,4}?\s+notiz\w*"
    r"|\bwas\s+steht\s+in\s+(?:\S+\s+){0,2}?notiz\w*"
)


def _zerlegen(text: str) -> list[str]:
    geschuetzt = [(m.start(), m.end()) for m in _ZITAT.finditer(text)]
    teile: list[str] = []
    anfang = 0
    for trenner in _TRENNER.finditer(text):
        if any(a <= trenner.start() < b for a, b in geschuetzt):
            continue
        teile.append(text[anfang:trenner.start()])
        anfang = trenner.end()
    teile.append(text[anfang:])
    return [teil.strip(" ,;.!?") for teil in teile if teil.strip(" ,;.!?")]


def _schritt_erkennen(teil: str) -> Schritt | None:
    n = normalisieren(teil)
    if not n:
        return None
    objekt = loeschen(n)
    if objekt is not None:
        if massenloeschung(n):
            return None
        suche = {"todo": "search_todos", "termin": "search_appointments", "notiz": "search_notes"}[objekt]
        ziel = {"todo": "delete_todo", "termin": "delete_appointment", "notiz": "delete_note"}[objekt]
        return Schritt(teil, f"{objekt}_loeschen", (suche, ziel), (ziel,), True)
    if termin_erledigen(n):
        return Schritt(teil, "termin_erledigen", ("search_appointments", "complete_appointment"),
                       ("complete_appointment",), True)
    if todo_erledigen(n):
        return Schritt(teil, "todo_erledigen", ("search_todos", "complete_todo"), ("complete_todo",), True)
    if todo_aendern(n):
        return Schritt(teil, "todo_aendern", ("search_todos", "update_todo"), ("update_todo",), True)
    if termin_aendern(n):
        return Schritt(teil, "termin_aendern", ("search_appointments", "update_appointment"), ("update_appointment",), True)
    if notiz_anhaengen(n):
        return Schritt(teil, "notiz_anhaengen", ("search_notes", "append_to_note"), ("append_to_note",), True)
    if _NOTIZ_LESEN.search(n) and not _VERNEINT.search(n):
        return Schritt(teil, "notiz_lesen", ("search_notes", "read_note"), ("read_note",), False)
    todos, termine = uebersicht(n)
    if todos != termine:      # genau eine Übersicht je Schritt
        return (Schritt(teil, "todos_uebersicht", ("list_todos", "search_todos"), ("list_todos",), False) if todos
                else Schritt(teil, "termine_uebersicht", ("list_appointments",), ("list_appointments",), False))
    if _ANLEGEN.search(n) and not _VERNEINT.search(n):
        art = erster_gegenstand(n)
        werkzeug = {"todo": "create_todo", "termin": "create_calendar_event", "notiz": "create_note"}.get(art or "")
        if werkzeug:
            return Schritt(teil, f"{art}_anlegen", (werkzeug,), (werkzeug,), True)
    return None


def schritte(text: str | None) -> list[Schritt]:
    """Schritte eines mehrstufigen DLive-Auftrags – oder ``[]`` (kein mehrstufiger Auftrag: dann gilt alles wie bisher).

    Ein Teil ohne eigenes Verb, aber mit Eintrag („… und das ToDo B auf Montag“), übernimmt die Art des Schritts davor."""
    roh = text or ""
    doppelpunkt = re.search(r":(?:\s|$)", roh)
    kopf, rest = (roh[:doppelpunkt.start()], roh[doppelpunkt.start():]) if doppelpunkt else (roh, "")
    teile = _zerlegen(kopf)
    if len(teile) < 2:
        return []
    if rest.strip(": "):
        teile[-1] += rest
    erkannt: list[Schritt] = []
    for teil in teile:
        schritt = _schritt_erkennen(teil)
        if schritt is None and erkannt and _GEGENSTAND_WORT.search(normalisieren(teil)):
            vorher = erkannt[-1]
            schritt = Schritt(f"{vorher.text.split(maxsplit=1)[0]} {teil}", vorher.art, vorher.werkzeuge, vorher.ziel,
                              vorher.schreibt)
        if schritt is None:
            return []
        erkannt.append(schritt)
    if not any(s.schreibt for s in erkannt) or len(erkannt) > HOECHSTENS_SCHRITTE:
        return []
    return erkannt
