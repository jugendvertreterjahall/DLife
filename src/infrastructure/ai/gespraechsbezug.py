"""Folgeaufträge mit Bezug auf vorherige Einträge (E26 Paket 5, Phase 0 des Masterauftrags vom 09.12.2026).

„Verschiebe es auf Montag“, „Hake es ab“, „Ändere die Uhrzeit des gerade erstellten Termins auf 15 Uhr“, „Ergänze noch
Eier“, „Ergänze das noch in meiner Notiz“: Ohne Titel im Satz fand Jarvis vorher keinen Eintrag – er fragte nach oder
riet. Jetzt merkt sich ein Gesprächskontext je Chat, welche Einträge zuletzt angelegt, geändert oder eindeutig gefunden
wurden – nur aus GEPRÜFTEN Werkzeugergebnissen, nie aus Modelltext – und löst Bezüge so auf:

* Ein Folgeauftrag, der außer dem Bezug („es“, „den Termin“, „das gerade erstellte ToDo“) nichts Eigenes nennt, wird auf
  den passenden Eintrag aufgelöst und DIREKT mit dessen ID ausgeführt (kein Modell nötig). Der ausdrückliche Satz
  („Verschiebe das ToDo „Mathe lernen“ auf 2026-12-14“) dient als Anfrage für die Schutzregeln der Werkzeuge.
* Nennt der Satz einen eigenen Titel, bleibt alles wie bisher.
* Fehlt ein passender Eintrag, ist er mehrdeutig oder schon gelöscht, fragt Jarvis nach – nichts wird geraten. Auf diese
  Rückfrage genügt eine kurze Antwort („Montag“, „Mathe lernen“, „das erste“, „ja“): Sie wird mit dem ursprünglichen
  Auftrag zusammen aufgelöst (gilt nur für die unmittelbar folgende Nachricht).
"""
from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from Kalender.kalender_utils import berlin_heute
from src.application.services.suche import trefferzeilen
from src.infrastructure.ai import anfragedatum
from src.infrastructure.ai import dlive_absicht as absicht

ART_NAME = {"todo": "das ToDo", "termin": "den Termin", "notiz": "die Notiz"}
_ART_DATIV = {"todo": "dem ToDo", "termin": "dem Termin", "notiz": "der Notiz"}
_ART_GENITIV = {"todo": "des ToDos", "termin": "des Termins", "notiz": "der Notiz"}
_ART_WORT = {"todo": "ToDo", "termin": "Termin", "notiz": "Notiz"}


@dataclass
class Eintrag:
    art: str                    # "todo" | "termin" | "notiz"
    id: str
    titel: str
    runde: int = 0
    geloescht: bool = False


@dataclass
class Aufloesung:
    anfrage: str                                # ggf. ausdrücklich gemachte Anfrage
    eintrag: Eintrag | None = None
    direkt: dict[str, Any] | None = None        # Direktaktion für den Chat (execute/clarification)
    hinweis: str | None = None                  # für das Thinking-Panel


@dataclass
class _Offen:
    """Eigene offene Rückfrage – gilt nur für die unmittelbar folgende Nachricht."""
    anfrage: str                                # der ursprüngliche Folgeauftrag
    frage: str                                  # "eintrag" | "tag" | "aenderung" | "titel" | "loeschen"
    eintrag: Eintrag | None = None
    kandidaten: list[Eintrag] = field(default_factory=list)
    art: str | None = None
    text: str | None = None                     # beim Anhängen: der schon bekannte Text


_ORDNUNG = {"erste": 0, "ersten": 0, "erstes": 0, "erster": 0, "zweite": 1, "zweiten": 1, "zweites": 1, "zweiter": 1,
            "dritte": 2, "dritten": 2, "drittes": 2, "dritter": 2}
_ABBRUCH = re.compile(r"\b(?:abbrechen|vergiss\w*|doch nicht|stopp|lieber nicht|nein|nee)\b")
_JA = re.compile(r"(?:ja|jawohl|jo|ok|okay|gerne|gern|klar|bitte|ja bitte|ja gerne|mach das|mach es|ja mach das)\W*")
_WOCHENTAG = re.compile(r"\b(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)\b")
# „Ergänze das (noch) in meiner Notiz Erdkunde“, „Füge das meiner Notiz X hinzu“: „das“ ist der Text, X die Notiz.
_DAS_IN_NOTIZ = re.compile(
    r"^(?:bitte\s+)?(?:ergänz\w*|ergaenz\w*|füg\w*|fueg\w*|häng\w*|haeng\w*|schreib\w*)\s+(?:mir\s+)?(?:das|es|dies|diese[ns]?)"
    r"(?:\s+(?:bitte|noch|auch|mal))*\s+(?:(?:in|zu|an)\s+)?(?:meine[rnm]?|die|der|diese[rnm]?)\s+notiz")


# ------------------------------------------------------------------ Erkennung
_VERB = {
    "erledigen": re.compile(r"\b(?:hak\w*(?:\s+\S+){0,3}\s+ab|abhak\w*|erledig\w*|markier\w*(?:\s+\S+){0,4}\s+(?:als\s+)?"
                            r"(?:erledigt|fertig)|(?:setz|stell)\w*(?:\s+\S+){0,4}\s+auf\s+erledigt)\b"),
    "loeschen": re.compile(r"\b(?:lösch\w*|loesch\w*|entfern\w*|streich\w*)\b"),
    "umbenennen": re.compile(r"\b(?:umbenenn\w*|benenn\w*)\b"),
    "anhaengen": re.compile(r"\b(?:ergänz\w*|ergaenz\w*|füg\w*|fueg\w*|häng\w*|haeng\w*|schreib\w*)\b"),
    "aendern": re.compile(r"\b(?:verschieb\w*|verleg\w*|änder\w*|aender\w*|(?:setz|stell)\w*)\b"),
}
_TYP = re.compile(r"\b(todo|to-do|todos|termin|termins|termine|kalendereintrag\w*|notiz|notizen)\b")
_FUELL = re.compile(
    r"(?:es|ihn|ihm|sie|das|den|dem|der|die|des|diese[nmrs]?|dies|jene[nmrs]?|ein|eine[nmrs]?|mein\w*|dein\w*|unser\w*"
    r"|auf|um|von|vom|zu|zum|zur|in|im|ins|an|am|ab|als|für|fuer|bei|mit|nach|bis|hinzu|dazu|noch|bitte|mal|doch|jetzt"
    r"|gleich|auch|schon|nun|gerade|eben|soeben|zuletzt|vorhin|vorher|letzte\w*|erstellte\w*|angelegte\w*|eingetragene\w*"
    r"|genannte\w*|gefundene\w*|neue\w*|gesuchte\w*|uhr|uhrzeit|zeit|datum|titel|termin|termins|priorität|prioritaet|prio"
    r"|kategorie|beschreibung|hoch|niedrig|mittel|erledigt|fertig|done|todo|to-do|termine|notiz|notizen|kalendereintrag\w*"
    r"|verschieb\w*|verleg\w*|änder\w*|aender\w*|setz\w*|stell\w*|hak\w*|abhak\w*|erledig\w*|markier\w*|lösch\w*|loesch\w*"
    r"|entfern\w*|streich\w*|benenn\w*|umbenenn\w*|ergänz\w*|ergaenz\w*|füg\w*|fueg\w*|häng\w*|haeng\w*|schreib\w*|mach\w*"
    r"|\d+|morgens|abends|mittags|früh|frueh)"
)
_UHRZEIT = (r"\bum\s+(\d{1,2})(?:[:.](\d{2}))?(?:\s*uhr)?\b", r"\b(\d{1,2}):(\d{2})(?:\s*uhr)?\b",
            r"\b(\d{1,2})(?:[.:](\d{2}))?\s*uhr\b")


def _uhrzeit(text: str) -> str | None:
    t = text.lower()
    gefunden = set()
    for muster in _UHRZEIT:
        for treffer in re.finditer(muster, t):
            stunde, minute = int(treffer.group(1)), int(treffer.group(2) or 0)
            if 0 <= stunde <= 23 and 0 <= minute <= 59:
                gefunden.add(f"{stunde:02d}:{minute:02d}")
    return gefunden.pop() if len(gefunden) == 1 else None


def _absicht(n: str) -> str | None:
    """Welche Bearbeitung verlangt der Satz? Reihenfolge: erledigen, löschen, umbenennen, anhängen, ändern."""
    for name, muster in _VERB.items():
        if muster.search(n):
            return name
    return None


def _neuer_titel(roh: str) -> str | None:
    treffer = (re.search(r"\b(?:um)?benenn\w*\b.*?\bin\s+[„\"“]?(.+?)[“\"”]?\s+um\s*[.!?]?\s*$", roh, re.IGNORECASE)
               or re.search(r"\bumbenenn\w*\s+in\s+[„\"“]?(.+?)[“\"”]?\s*[.!?]?\s*$", roh, re.IGNORECASE))
    return treffer.group(1).strip() if treffer else None


def _prioritaet(n: str) -> str | None:
    if not re.search(r"\bpriorit\w*|\bprio\b|\bwichtig\w*|\bdringend\w*", n):
        return None
    if re.search(r"\b(?:hoch|wichtig\w*|dringend\w*)\b", n):
        return "Hoch"
    if re.search(r"\bniedrig\b", n):
        return "Niedrig"
    if re.search(r"\bmittel\b", n):
        return "Mittel"
    return None


def _anhang(roh: str) -> str | None:
    """Was angehängt werden soll: Text nach „: “, sonst nach „noch“/„auch“ (ohne Ziel- und Füllwörter)."""
    teile = re.split(r":(?:\s|$)", roh, maxsplit=1)
    if len(teile) == 2 and teile[1].strip():
        return teile[1].strip()
    text = re.sub(r"\b(?:in|zu|an)\s+(?:meine[rn]?|die|der|diese[rn]?|dieser)\s+(?:\w+\s+)?notiz\w*\b", " ", roh,
                  flags=re.IGNORECASE)
    text = re.sub(r"^\s*(?:bitte\s+)?(?:ergänz\w*|ergaenz\w*|füg\w*|fueg\w*|häng\w*|haeng\w*|schreib\w*)\s+", "", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\b(?:bitte|noch|auch|dazu|hinzu|an)\b", " ", text, flags=re.IGNORECASE)
    text = " ".join(text.split()).strip(" .!?")
    return text or None


def _notiz_titel(roh: str) -> str | None:
    """„Ergänze das noch in meiner Notiz Erdkunde“ → „Erdkunde“ (Text nach „Notiz“ ohne Schlusswörter wie „hinzu“)."""
    kopf = re.split(r":(?:\s|$)", roh, maxsplit=1)[0]
    treffer = re.search(r"\bnotiz\w*\s+[„\"“]?(.+?)[“\"”]?(?:\s+(?:noch|dazu|hinzu|an|ein))*\s*[.!?]?\s*$", kopf,
                        re.IGNORECASE)
    return treffer.group(1).strip() if treffer else None


def _ein_tag(text: str, heute: date) -> date | None:
    """Genau ein Tag („auf Montag“, „morgen“, „14.12.“) – ein Zeitraum („nächste Woche“) ist keiner."""
    tag = anfragedatum.zieldatum(text, heute)
    if tag is None:
        angaben = anfragedatum.angaben(text, heute)
        if len(angaben) == 1 and angaben[0].ein_tag:
            tag = angaben[0].von
    return tag


def _titel_genannt(titel: str, n: str) -> bool:
    """Nennt die (normalisierte) Antwort diesen Titel – ganz oder nur mit Wörtern daraus („Mathe“ → „Mathe lernen“)?"""
    t = re.findall(r"\w+", absicht.normalisieren(titel))
    a = re.findall(r"\w+", n)
    if t and f" {' '.join(t)} " in f" {' '.join(a)} ":
        return True
    eigene = [w for w in a if not _FUELL.fullmatch(w) and w not in _ORDNUNG]
    return bool(eigene) and all(w in t for w in eigene)


def _rest_ohne_bezug(roh: str, heute: date) -> list[str]:
    """Wörter, die übrig bleiben, wenn man Verb, Bezug, Felder, Tag/Uhrzeit und Füllwörter streicht – nennt der Satz
    etwas Eigenes (z. B. einen Titel), ist es kein reiner Folgeauftrag."""
    text = anfragedatum.ohne_angaben(roh, heute)
    for muster in _UHRZEIT:
        text = re.sub(muster, " ", text)
    woerter = re.findall(r"[\wäöüß-]+", text.lower())
    return [w for w in woerter if not _FUELL.fullmatch(w)]


class Gespraechskontext:
    """Zuletzt bearbeitete/gefundene Einträge eines Chats (nur aus geprüften Werkzeugergebnissen)."""

    HOECHSTENS = 12

    def __init__(self) -> None:
        self._eintraege: list[Eintrag] = []         # ältester zuerst
        self._titel_je_id: dict[str, str] = {}
        self._runde = 0
        self._offen: _Offen | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ Merken
    def zuruecksetzen(self) -> None:
        with self._lock:
            self._eintraege.clear()
            self._titel_je_id.clear()
            self._runde = 0
            self._offen = None

    def neue_runde(self) -> None:
        """Für Nachrichten, die nicht über ``aufloesen`` laufen (z. B. Antwort auf eine andere offene Rückfrage)."""
        with self._lock:
            self._runde += 1
            self._offen = None

    def _hinzufuegen(self, art: str, kennung: Any, titel: Any) -> None:
        kennung, titel = str(kennung or "").strip(), str(titel or "").strip()
        if not kennung:
            return
        titel = titel or self._titel_je_id.get(kennung, "")
        self._eintraege = [e for e in self._eintraege if not (e.art == art and e.id == kennung)]
        self._eintraege.append(Eintrag(art, kennung, titel, self._runde))
        del self._eintraege[:-self.HOECHSTENS]

    def merken(self, werkzeug: str, argumente: Any, ergebnis: Any) -> None:
        """Ein ausgeführter Werkzeugaufruf. Nur Erfolge zählen; Löschungen markieren den Eintrag als gelöscht."""
        if not isinstance(ergebnis, dict) or ergebnis.get("success") is not True or ergebnis.get("status") != "success":
            return
        name = str(werkzeug or "").removeprefix("tool_")
        argumente = argumente if isinstance(argumente, dict) else {}
        inhalt = ergebnis.get("result")
        daten = inhalt if isinstance(inhalt, dict) else {}
        with self._lock:
            if name.startswith("search_") and isinstance(inhalt, str):
                art = {"search_todos": "todo", "search_appointments": "termin", "search_notes": "notiz"}.get(name)
                zeilen = trefferzeilen(inhalt)
                for kennung, titel in zeilen:
                    self._titel_je_id[kennung] = titel
                if art and len(zeilen) == 1 and not anfrage_teilweise(inhalt):
                    self._hinzufuegen(art, *zeilen[0])
                return
            if name == "create_todo" and isinstance(inhalt, str):
                liste = re.sub(r"^Created \d+ ToDo\(s\):\s*", "", inhalt)      # „Created 2 ToDo(s): A (ID: x); B (ID: y)“
                for titel, kennung in re.findall(r"(.+?) \(ID: ([^)]+)\)(?:; |$)", liste):
                    self._hinzufuegen("todo", kennung, titel)
            elif name == "create_note" and isinstance(inhalt, str):
                for titel, kennung in re.findall(r"created note: (.+?) \(ID: ([^)]+)\)", inhalt):
                    self._hinzufuegen("notiz", kennung, titel)
            elif name in {"complete_todo", "update_todo"}:
                self._hinzufuegen("todo", daten.get("id"), daten.get("titel"))
            elif name in {"create_calendar_event", "update_appointment", "complete_appointment"}:
                self._hinzufuegen("termin", daten.get("id"), daten.get("titel"))
            elif name == "append_to_note":
                self._hinzufuegen("notiz", daten.get("id"), daten.get("titel"))
            elif name == "read_note":
                kennung = str(argumente.get("note_id") or "").removeprefix("id=").strip()
                if kennung in self._titel_je_id:
                    self._hinzufuegen("notiz", kennung, self._titel_je_id[kennung])
            elif name in {"delete_todo", "delete_appointment", "delete_note"}:
                art = {"delete_todo": "todo", "delete_appointment": "termin", "delete_note": "notiz"}[name]
                for eintrag in self._eintraege:
                    if eintrag.art == art and eintrag.id == str(daten.get("id")):
                        eintrag.geloescht = True
                        eintrag.runde = self._runde

    # ------------------------------------------------------------------ Auflösen
    def aufloesen(self, anfrage: str, *, verlauf: list[dict[str, Any]] | None = None,
                  heute: Callable[[], date] | None = None) -> Aufloesung:
        """Löst einen Folgeauftrag ohne eigenen Titel auf (siehe Modultext). Beginnt danach eine neue Gesprächsrunde."""
        tag = (heute or berlin_heute)()
        with self._lock:
            offen, self._offen = self._offen, None
            ergebnis = self._antwort(anfrage, offen, tag) if offen else None
            if ergebnis is None:
                ergebnis = self._aufloesen(anfrage, verlauf or [], tag)
            self._runde += 1
            return ergebnis

    def _antwort(self, antwort: str, offen: _Offen, heute: date) -> Aufloesung | None:
        """Kurze Antwort auf die eigene Rückfrage → zusammen mit dem ursprünglichen Auftrag auflösen. Ein neuer Auftrag
        oder eine Frage läuft normal weiter (None)."""
        n = absicht.normalisieren(antwort)
        woerter = re.findall(r"\w+", n)
        if not woerter or len(woerter) > 8 or "?" in antwort:
            return None
        if _ABBRUCH.search(n) and _absicht(n) is None:
            return Aufloesung(antwort, offen.eintrag, {"kind": "cancel", "prompt": "Okay, ich habe nichts geändert."},
                              "Rückfrage abgebrochen – nichts geändert.")
        if offen.frage == "eintrag":
            gewaehlt = [e for e in offen.kandidaten if _titel_genannt(e.titel, n)]
            if len(gewaehlt) != 1:
                nummer = next((_ORDNUNG[w] for w in woerter if w in _ORDNUNG), None)
                if nummer is None and re.search(r"\bletzte\w*\b", n):
                    nummer = len(offen.kandidaten) - 1
                gewaehlt = [offen.kandidaten[nummer]] if nummer is not None and nummer < len(offen.kandidaten) else []
            return self._aufloesen(offen.anfrage, [], heute, erzwungen=gewaehlt[0]) if len(gewaehlt) == 1 else None
        if _absicht(n) is not None:
            return None                                     # ein neuer Auftrag, keine Antwort
        if offen.frage == "tag" and offen.eintrag is not None:
            tag = _ein_tag(antwort, heute)
            zeitraum = anfragedatum.zeitraum(offen.anfrage, heute)
            if tag and zeitraum and not zeitraum[0] <= tag <= zeitraum[1] and _WOCHENTAG.search(n) \
                    and not re.search(r"\d", n):
                # „Verschiebe es auf nächste Woche“ – „Mittwoch“: der Mittwoch IN diesem Zeitraum
                kandidat = zeitraum[0] + timedelta(days=(tag.weekday() - zeitraum[0].weekday()) % 7)
                tag = kandidat if kandidat <= zeitraum[1] else tag
            return self._aufloesen(offen.anfrage, [], heute, erzwungen=offen.eintrag, tag=tag) if tag else None
        if offen.frage == "aenderung" and offen.eintrag is not None:
            return self._aufloesen(f"{offen.anfrage.rstrip(' .!?')} {antwort}", [], heute, erzwungen=offen.eintrag)
        if offen.frage == "loeschen" and offen.eintrag is not None and _JA.fullmatch(n.strip()):
            return self._aufloesen("Lösche es", [], heute, erzwungen=offen.eintrag)
        if offen.frage == "titel":
            titel = antwort.strip().strip(" .!?„“\"”")
            if titel:
                if offen.art == "notiz" and offen.text:
                    anfrage = f"Füge der Notiz „{titel}“ hinzu: {offen.text}"
                else:
                    gemeint = f"{ART_NAME[offen.art]} „{titel}“" if offen.art else f"„{titel}“"
                    anfrage = f"{offen.anfrage.rstrip(' .!?')} – gemeint ist {gemeint}"
                return Aufloesung(anfrage, None, None, f"Rückfrage beantwortet → {anfrage[:160]}")
        return None

    def _aufloesen(self, roh: str, verlauf: list[dict[str, Any]], heute: date, *, erzwungen: Eintrag | None = None,
                   tag: date | None = None) -> Aufloesung:
        """``erzwungen``/``tag``: aus der Antwort auf eine Rückfrage (Eintrag bzw. Tag stehen dann schon fest)."""
        n = absicht.normalisieren(roh)
        art_absicht = _absicht(n)
        if art_absicht is None or re.search(r"\b(?:nicht|kein\w*|nie)\b", n):
            return Aufloesung(roh)
        # Anlegen ist kein Folgeauftrag („Füge noch ein ToDo Milch hinzu“, „Lege einen Termin … an“).
        if re.search(r"\b(?:neue[nrs]?|anleg\w*|leg\w*(?:\s+\S+){0,6}\s+an|erstelle?|trag\w*(?:\s+\S+){0,6}\s+ein)\b", n) \
                or (art_absicht == "anhaengen" and re.search(r"\b(?:ein(?:en)?\s+(?:todo|termin)|todo|termin)\b", n)):
            return Aufloesung(roh)
        typ = _TYP.search(n)
        art = None
        if typ:
            art = ("todo" if typ.group(1).startswith("to") else "termin"
                   if typ.group(1).startswith(("termin", "kalender")) else "notiz")
        neuer_titel = _neuer_titel(roh) if art_absicht == "umbenennen" else None
        if art_absicht == "anhaengen":
            if art not in (None, "notiz"):
                return Aufloesung(roh)
            text = _anhang(roh)
            bezug_auf_antwort = text is None or re.fullmatch(r"(?:das|es|dies|diese[ns]?)", text.strip().lower() or "")
            ziel_benannt = re.search(r"\bnotiz\w*\s+(?!noch\b|dazu\b|hinzu\b|an\b)[„\"“]?\w", n) and not re.search(
                r"\b(?:meine[rn]?|die|der|diese[rn]?)\s+notiz\w*\s*(?:$|noch|dazu|hinzu|an)", n)
            if ziel_benannt and erzwungen is None:
                # „Ergänze in meiner Notiz Einkauf …“ – Titel genannt: wie bisher. Ist der Text „das“ (= die letzte
                # Antwort von Jarvis), wird er ausdrücklich gemacht, damit genau diese Antwort angehängt wird.
                antwort = _letzte_antwort(verlauf) if bezug_auf_antwort or _DAS_IN_NOTIZ.search(n) else None
                titel = _notiz_titel(roh) if antwort else None
                if antwort and titel:
                    anfrage = f"Füge der Notiz „{titel}“ hinzu: {antwort}"
                    return Aufloesung(anfrage, None, None, f"Bezug aufgelöst: „das“ = letzte Antwort → Notiz „{titel}“")
                return Aufloesung(roh)
            eintrag = erzwungen or self._letzter("notiz")
            if eintrag is None:
                return self._rueckfrage(roh, "Welche Notiz meinst du? Nenne bitte ihren Titel.", frage="titel",
                                        art="notiz", zusatz=_letzte_antwort(verlauf) if bezug_auf_antwort else text)
            if eintrag.geloescht:
                return self._rueckfrage(roh, f"Die Notiz „{eintrag.titel}“ ist bereits gelöscht.")
            if bezug_auf_antwort:
                text = _letzte_antwort(verlauf)
                if not text:
                    return self._rueckfrage(roh, "Was genau soll ich in der Notiz ergänzen?")
            satz = f"Füge der Notiz „{eintrag.titel}“ hinzu: {text}"
            return self._ausfuehren(satz, eintrag, "append_to_note", {"note_id": eintrag.id, "text": text})
        # Nennt der Satz außer Bezug, Feldern und Werten etwas Eigenes (einen Titel), bleibt alles wie bisher.
        rest = _rest_ohne_bezug(roh if neuer_titel is None else roh.replace(neuer_titel, " "), heute)
        if rest and erzwungen is None:
            return Aufloesung(roh)
        if erzwungen is not None:
            eintrag = erzwungen
        else:
            # Ohne Typwort: Erledigen/Verschieben betrifft nur ToDos und Termine, Löschen jede Art.
            arten = (art,) if art else (None if art_absicht == "loeschen" else ("todo", "termin"))
            eintrag = self._letzter(arten)
            if eintrag is None:
                return self._rueckfrage(roh, f"Worauf beziehst du dich? Nenne bitte den Titel "
                                             f"{_ART_GENITIV.get(art, 'des Eintrags')}.", frage="titel", art=art)
            mehrdeutig = self._mehrdeutig(eintrag, arten)
            if mehrdeutig:
                return self._rueckfrage(roh, "Meinst du " + " oder ".join(f"„{e.titel}“" for e in mehrdeutig)
                                        + "? Nenne bitte den Titel.", frage="eintrag", kandidaten=mehrdeutig)
        if eintrag.geloescht:
            return self._rueckfrage(roh, f"{_ART_WORT[eintrag.art]} „{eintrag.titel}“ ist bereits gelöscht.")
        objekt = f"{ART_NAME[eintrag.art]} „{eintrag.titel}“"
        objekt_dativ = f"{_ART_DATIV[eintrag.art]} „{eintrag.titel}“"
        if art_absicht == "erledigen":
            if eintrag.art == "notiz":
                return self._rueckfrage(roh, f"Notizen haben in DLive keinen Erledigt-Status. Soll ich {objekt} "
                                             "stattdessen löschen (Papierkorb)?", eintrag, frage="loeschen")
            if eintrag.art == "termin":
                return self._ausfuehren(f"Markiere {objekt} als erledigt", eintrag, "complete_appointment",
                                        {"termin_id": eintrag.id})
            return self._ausfuehren(f"Hake {objekt} ab", eintrag, "complete_todo", {"todo_id": eintrag.id})
        if art_absicht == "loeschen":
            werkzeug, schluessel = {"todo": ("delete_todo", "todo_id"), "termin": ("delete_appointment", "termin_id"),
                                    "notiz": ("delete_note", "note_id")}[eintrag.art]
            return self._ausfuehren(f"Lösche {objekt}", eintrag, werkzeug, {schluessel: eintrag.id})
        if eintrag.art == "notiz":
            return self._rueckfrage(roh, f"Notizen kann ich ergänzen oder löschen. Was soll ich mit {objekt} tun?", eintrag)
        if tag is None:
            tag = _ein_tag(roh, heute)
            if tag is None and anfragedatum.angaben(roh, heute):
                # „auf nächste Woche“: ein Zeitraum ist kein Tag – nachfragen statt Montag zu raten
                return self._rueckfrage(roh, f"Auf welchen Tag genau soll ich {objekt} verschieben?", eintrag, frage="tag")
        zeit = _uhrzeit(roh)
        prio = _prioritaet(n) if eintrag.art == "todo" else None
        argumente: dict[str, Any] = {}
        teile = []
        if neuer_titel:
            argumente["titel"] = neuer_titel
            teile.append(f"Benenne {objekt} in {neuer_titel} um")
        if tag:
            argumente["datum"] = tag.isoformat()
        if zeit:
            argumente["startzeit" if eintrag.art == "termin" else "uhrzeit"] = zeit
        if tag:
            teile.append(f"Verschiebe {objekt} auf {tag.isoformat()}" + (f" um {zeit} Uhr" if zeit else ""))
        elif zeit:
            teile.append(f"Ändere die Uhrzeit von {objekt_dativ} auf {zeit} Uhr")
        if prio:
            argumente["prioritaet"] = prio
            teile.append(f"Setze die Priorität von {objekt_dativ} auf {prio}")
        if not argumente:
            return self._rueckfrage(roh, f"Was soll ich an {objekt_dativ} ändern?", eintrag, frage="aenderung")
        schluessel = "todo_id" if eintrag.art == "todo" else "termin_id"
        werkzeug = "update_todo" if eintrag.art == "todo" else "update_appointment"
        return self._ausfuehren(" und ".join(teile), eintrag, werkzeug, {schluessel: eintrag.id, **argumente})

    def _letzter(self, arten: str | tuple[str, ...] | None) -> Eintrag | None:
        arten = (arten,) if isinstance(arten, str) else arten
        kandidaten = [e for e in self._eintraege if arten is None or e.art in arten]
        return kandidaten[-1] if kandidaten else None

    def _mehrdeutig(self, eintrag: Eintrag, arten: tuple[str, ...] | None) -> list[Eintrag]:
        """Mehrere in Frage kommende Einträge aus derselben (letzten) Runde → „es“ ist nicht eindeutig."""
        gleich = [e for e in self._eintraege
                  if (arten is None or e.art in arten) and e.runde == eintrag.runde and not e.geloescht]
        return gleich if len(gleich) > 1 else []

    @staticmethod
    def _ausfuehren(satz: str, eintrag: Eintrag, werkzeug: str, argumente: dict[str, Any]) -> Aufloesung:
        return Aufloesung(satz, eintrag, {"kind": "execute", "tool_name": werkzeug, "arguments": argumente,
                                          "source_text": satz},
                          f"Bezug aufgelöst: {_ART_WORT[eintrag.art]} „{eintrag.titel}“ → {satz}")

    def _rueckfrage(self, roh: str, text: str, eintrag: Eintrag | None = None, *, frage: str | None = None,
                    kandidaten: list[Eintrag] | None = None, art: str | None = None,
                    zusatz: str | None = None) -> Aufloesung:
        """Rückfrage statt Raten; mit ``frage`` wird die kurze Antwort der nächsten Nachricht zugeordnet."""
        if frage:
            self._offen = _Offen(roh, frage, eintrag, list(kandidaten or []), art, zusatz)
        return Aufloesung(roh, eintrag, {"kind": "clarification", "prompt": text, "pending": None},
                          "Bezug nicht eindeutig auflösbar – Rückfrage statt Raten.")


def anfrage_teilweise(suchergebnis: str) -> bool:
    kopf = suchergebnis.lstrip().split("\n", 1)[0].casefold()
    return "(partial match" in kopf


def _letzte_antwort(verlauf: list[dict[str, Any]]) -> str | None:
    """Die letzte Jarvis-Antwort im Chatverlauf (Format des Hauptprogramms: rolle/text, sonst role/content)."""
    for eintrag in reversed(verlauf):
        rolle = eintrag.get("rolle") or eintrag.get("role")
        text = str(eintrag.get("text") or eintrag.get("content") or "").strip()
        if rolle in {"assistant", "jarvis"} and text:
            return text
    return None
