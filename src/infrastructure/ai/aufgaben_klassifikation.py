"""Aufgabenklassifikation für Jarvis: Welche Art Aufgabe ist das – und was braucht sie?

Bewusst regelbasiert und nachvollziehbar: Die Einstufung steht vor dem ersten Modellaufruf fest,
kostet nichts und ist begründbar (``gruende``). Sie entscheidet NICHT über Berechtigungen – welche
Werkzeuge angeboten werden, bestimmen weiterhin ``DLiveInternalTools.tool_schemas_for_request`` und
die Coding-Werkzeuge. Sie bestimmt,
* ob eine Aufgabe direkt aus dem Modellwissen beantwortet wird (keine Dateisuche, kein Projekt),
* ob Projektkontext bzw. eine Dateisuche sinnvoll ist,
* ob zum Erfolg eine Dateiänderung gehört (vorher reichte das Wort „erstelle“ dafür),
* welche Teilaufgaben eine Antwort vollständig abdecken muss (Grundlage der Selbstkontrolle).

Die neun Typen aus dem Reparaturauftrag plus ``APP_AKTION`` (ToDo, Termin, Notiz, Lernschritt,
Word-Datei in DLive), weil diese Aktionen in DLive eigene, freigabepflichtige Werkzeuge haben, und
``APP_ABFRAGE`` (E26 Paket 1: Übersicht eigener ToDos/Termine – Antwort nur aus den DLive-Daten).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from src.infrastructure.ai import dlive_absicht


class Aufgabentyp(str, Enum):
    WISSENSFRAGE = "allgemeine_wissensfrage"
    ERKLAERUNG_LERNEN = "erklaerung_lernaufgabe"
    RECHERCHE = "recherche"
    DATEISUCHE = "lokale_dateisuche"
    DATEI_ANALYSE = "datei_analyse"
    CODING = "coding"
    PROJEKTANALYSE = "projektanalyse"
    PROJEKTAENDERUNG = "projektaenderung"
    MEHRSTUFIG = "mehrstufiger_agentenauftrag"
    APP_AKTION = "app_aktion"
    APP_ABFRAGE = "app_abfrage"


class Notizabsicht(str, Enum):
    """Bezug einer Anfrage auf EIGENE Notizen (F21 Stufe 1, Freigabe des Nutzers 21.11.2026).

    Entscheidet, wann eine Notizantwort als erfüllt gilt: Inhalt nur nach erfolgreichem ``read_note``,
    Titel schon nach einer erfolgreichen Notizsuche."""
    INHALT = "inhalt"
    TITEL = "titel"


BEZEICHNUNG = {
    Aufgabentyp.WISSENSFRAGE: "Allgemeine Wissensfrage",
    Aufgabentyp.ERKLAERUNG_LERNEN: "Erklärung/Lernaufgabe",
    Aufgabentyp.RECHERCHE: "Rechercheauftrag",
    Aufgabentyp.DATEISUCHE: "Lokale Dateisuche",
    Aufgabentyp.DATEI_ANALYSE: "Datei-Analyse",
    Aufgabentyp.CODING: "Coding-Aufgabe",
    Aufgabentyp.PROJEKTANALYSE: "Projektanalyse",
    Aufgabentyp.PROJEKTAENDERUNG: "Projektänderung",
    Aufgabentyp.MEHRSTUFIG: "Mehrstufiger Agentenauftrag",
    Aufgabentyp.APP_AKTION: "DLive-Aktion",
    Aufgabentyp.APP_ABFRAGE: "DLive-Abfrage",
}


@dataclass(frozen=True, slots=True)
class Aufgabenprofil:
    typ: Aufgabentyp
    braucht_werkzeuge: bool
    braucht_projektkontext: bool
    braucht_dateiaenderung: bool
    darf_dateien_durchsuchen: bool
    teilaufgaben: tuple[str, ...] = ()
    fehlende_faehigkeit: str | None = None      # z. B. "Websuche" – ehrlich benennen statt vortäuschen
    gruende: tuple[str, ...] = ()
    notizabsicht: Notizabsicht | None = None    # F21: Inhalt oder nur Titel eigener Notizen verlangt?
    dlive_schritte: tuple[Any, ...] = ()        # E26 Paket 3: Schritte eines mehrstufigen DLive-Auftrags (dlive_absicht.Schritt)

    @property
    def direkt_beantworten(self) -> bool:
        """Lösbar allein aus dem Modellwissen: ohne Werkzeuge, ohne Projekt, ohne Dateiänderung."""
        return not (self.braucht_werkzeuge or self.braucht_projektkontext or self.braucht_dateiaenderung)

    @property
    def bezeichnung(self) -> str:
        return BEZEICHNUNG[self.typ]

    def als_dict(self) -> dict[str, Any]:
        return {
            "typ": self.typ.value, "bezeichnung": self.bezeichnung, "direkt": self.direkt_beantworten,
            "werkzeuge": self.braucht_werkzeuge, "projekt": self.braucht_projektkontext,
            "dateiaenderung": self.braucht_dateiaenderung, "teilaufgaben": list(self.teilaufgaben),
            "fehlende_faehigkeit": self.fehlende_faehigkeit, "gruende": list(self.gruende),
            "notizabsicht": self.notizabsicht.value if self.notizabsicht else None,
            "schritte": [schritt.text for schritt in self.dlive_schritte],
        }


# ------------------------------------------------------------------ Signale
_PFAD = re.compile(
    r"(?:[\w.\-]+[\\/])+[\w.\-]+"
    r"|\b[\w\-]+\.(?:py|pyw|js|ts|tsx|jsx|java|cs|cpp|hpp|c|h|go|rs|rb|php|html|css|scss|json|ya?ml|toml|ini|cfg|sql|sh|bat|ps1|md)\b"
)
_CODE_STARK = re.compile(
    r"\b(?:code|quellcode|codebasis|coding|programmier\w*|programmcode|python\w*|javascript|typescript|skript\w*|script"
    r"|bugs?|bugfix\w*|debug\w*|stacktrace|traceback|exception|syntaxfehler|kompilier\w*|compiler|refaktor\w*|refactor\w*"
    r"|pytest|unittest|unit-?tests?|testfall|testfälle|repository|repo|git|commit|branch|pull request|ollama\w*"
    r"|tkinter|customtkinter|sqlite|regex|endpoint|backend|frontend|importerror|modulenotfounderror)\b"
)
# Eigennamen der App zählen nur zusammen mit Fehler-/Analyse-/Änderungsbezug als Projektbezug –
# Nutzer sprechen Jarvis mit Namen an („moin jarvis …“), das ist kein Programmierauftrag.
_PROJEKTNAME = re.compile(r"\b(?:dlive|jarvis)\b")
_CODE_SCHWACH = re.compile(
    r"\b(?:funktion\w*|methode\w*|klasse\w*|modul\w*|variable\w*|parameter\w*|client\w*|server\w*|datenbank\w*"
    r"|schnittstelle\w*|api|schema\w*|programm\w*|anwendung|app|werkzeug\w*|tests?|function|class|method)\b"
)
_BEZEICHNER = re.compile(r"`[^`\n]{2,80}`|\b[a-z][a-z0-9]*_[a-z0-9_]+\b|\b[a-z]+[A-Z][A-Za-z0-9]+\b")
_PROJEKTBEZUG = re.compile(
    r"\b(?:mein\w*|unser\w*|im|in\s+(?:der|dem|diesem|dieser))\s+(?:[\w\-]+\s+){0,2}?[\w\-]*"
    r"(?:projekt|repo|repository|code|quellcode|programm|anwendung|app|skript|client|modul|datei|klasse|funktion)\w*"
    r"|\b(?:the|this|my|our)\s+(?:project|repo|repository|codebase|code)\b"
)
_AENDERN = re.compile(
    r"\b(?:änder\w*|aender\w*|bearbeit\w*|reparier\w*|beheb\w*|fix\w*|implementier\w*|ergänz\w*|ergaenz\w*"
    r"|hinzufüg\w*|hinzufueg\w*|füg\w*\s+(?:\w+\s+){0,4}hinzu|fueg\w*\s+(?:\w+\s+){0,4}hinzu|erstell\w*|schreib\w*"
    r"|lösch\w*|loesch\w*|entfern\w*|benenn\w*\s+(?:\w+\s+){0,3}um|aktualisier\w*|updat\w*|bau\w*|ersetz\w*"
    r"|verbesser\w*|optimier\w*|modify|edit|implement|add|create|write|remove|delete|rename|change|update|refactor)\b"
)
_ANALYSIEREN = re.compile(
    r"\b(?:untersuch\w*|analysier\w*|prüf\w*|pruef\w*|überprüf\w*|ueberpruef\w*|find\w*\s+(?:\w+\s+){0,3}(?:fehler|ursache|heraus)"
    r"|warum|wieso|weshalb|erklär\w*|erklaer\w*|review\w*|inspect\w*|analy[sz]e|investigate|wo\s+(?:wird|ist|steht|liegt)"
    r"|wie\s+funktioniert|zeig\w*\s+mir\s+wo)\b"
)
_FEHLER = re.compile(
    r"\b(?:fehler\w*|bugs?|absturz|abstürz\w*|abstuerz\w*|crash\w*|exception|traceback|kaputt|error)\b"
    r"|funktioniert\s+nicht|geht\s+nicht"
)
_SUCHEN = re.compile(
    r"\b(?:such\w*|find\w*|zeig\w*|öffne\w*|oeffne\w*|durchsuch\w*|search|locate)\b"
    r"|\bwo\s+(?:ist|sind|liegt|liegen|finde|steht|stehen|habe\s+ich)\b|\blist\w*\s+(?:mir\s+)?(?:alle\s+)?mein\w*"
)
_DATEIOBJEKT = re.compile(
    r"\b(?:datei\w*|dokument\w*|mitschrift\w*|notiz\w*|unterlage\w*|aufzeichnung\w*|aufschrieb\w*|lernzettel\w*"
    r"|ausarbeitung\w*|präsentation\w*|praesentation\w*|pdf\w*|word|ordner\w*|foto\w*|bild\w*|screenshot\w*|markdown"
    r"|files?|documents?|notes?)\b"
)
_BESITZ = re.compile(r"\b(?:mein\w*|unser\w*|in\s+dlive|auf\s+meinem|im\s+ordner|my|our)\b")
_LESEN_AUSWERTEN = re.compile(
    r"\b(?:fass\w*\s+(?:[\w\-]+\s+){0,6}zusammen|zusammenfassen|lies|lese\w*|werte?\s+(?:\w+\s+){0,4}aus|auswert\w*"
    r"|vergleich\w*|analysier\w*|prüf\w*|pruef\w*|summari[sz]e|read)\b"
)
_RECHERCHE = re.compile(
    r"\b(?:recherchier\w*|recherche\w*|im\s+internet|im\s+netz|online\s+(?:nach\w*|such\w*|recherch\w*)"
    r"|aktuelle[nrs]?\s+(?:informationen|infos|nachrichten|news|zahlen|preise|kurse|entwicklungen|stand)"
    r"|neueste[nrs]?|heutige[nrs]?\s+(?:nachrichten|news)|quellenangaben|mit\s+quellen|look\s+up|research)\b"
)
_LERNEN = re.compile(
    r"\b(?:lernunterlage\w*|lernzettel\w*|lernblatt\w*|lernskript\w*|lernkarte\w*|zusammenfassung\w*|klausur\w*"
    r"|prüfung\w*|pruefung\w*|abitur\w*|abi|übungsaufgabe\w*|uebungsaufgabe\w*|übung\w*|uebung\w*|quiz\w*"
    r"|karteikarte\w*|erklär\w*|erklaer\w*|beibring\w*|lern\w*|verstehen|referat\w*|hausaufgabe\w*|aufsatz\w*"
    r"|erörterung\w*|eroerterung\w*|interpretation\w*|quellenanalyse|unterricht\w*|stoff|thema|themen"
    r"|explain\w*|summary|summari[sz]e|exam\w*|flashcards?|study|homework|essay)\b"
    r"|\bbring\w*\s+mir\s+(?:\w+\s+){0,3}bei\b"
)
_APP_OBJEKT = (
    r"(?:todos?|to-?dos?|aufgabenliste|termin\w*|kalender\w*|kalendereintr\w*|erinnerung\w*|notiz\w*|lernschritt\w*"
    r"|word-?datei\w*|word-?dokument\w*|docx)"
)
_APP_VERB = (
    r"(?:erstell\w*|anleg\w*|leg\w*|trag\w*|eintrag\w*|füg\w*|fueg\w*|hinzufüg\w*|hinzufueg\w*|mach\w*|setz\w*"
    r"|speicher\w*|lösch\w*|loesch\w*|erledig\w*|markier\w*|verschieb\w*|plan\w*|create|add|schedule|save"
    r"|abhak\w*|hak\w*)"   # E20 P1: „Hake das ToDo … ab“ / „… abhaken“ ist eine DLive-Aktion (ToDo erledigen)
)
_APP_AKTION = re.compile(
    rf"\b{_APP_VERB}\b(?:\s+[\w\-:\"„“]+){{0,8}}?\s+{_APP_OBJEKT}\b"
    rf"|\b{_APP_OBJEKT}\b(?:\s+[\w\-:\"„“]+){{0,5}}?\s+{_APP_VERB}\b"
    r"|\berinner\w*\s+mich\b|\bin\s+meinen?\s+(?:kalender|lernplan|todo\w*)\b|\bauf\s+meine\s+(?:todo-?liste|liste)\b"
    # E26 Paket 4: „Notiere: …“, „Neues ToDo: …“, „Neue Notiz: …“ legen etwas an (vorher Wissensfrage ohne Werkzeug).
    r"|^\s*notier\w*|\bnotiere?\s+(?:dir|mir|bitte)\b|\bneue[nrs]?\s+(?:todo|to-?do|termin\w*|kalendereintr\w*|notiz)\b"
    r"|^\s*(?:neue\s+)?notiz\s*:"
)
_APP_NEGATION = re.compile(
    rf"\b(?:kein\w*|nicht|niemals|nie|no|don't|do\s+not)\b.{{0,40}}\b{_APP_OBJEKT}\b"
)
_FRAGE = re.compile(
    r"^\s*(?:wer|was|wann|wo|wie|warum|wieso|weshalb|welche\w*|wieviel\w*|wie\s+viel\w*|gibt\s+es|who|what|when|where|why|how)\b"
    r"|\?\s*$"
)

# ------------------------------------------------------------------ F21: eigene Notizen – Inhalt oder nur Titel?
# Live 21.11. (echter Jarvis-Pfad): „Was steht in meiner Notiz …?“ und „Welche Notizen habe ich …?“ liefen als
# Wissensfrage OHNE Werkzeuge; die Modelle erfanden Notizinhalte. Alle Muster arbeiten auf kleingeschriebenem Text.
_POSSESSIV = r"(?:mein(?:e|er|en|em|es)?|unser(?:e|er|en|em|es)?)"
# Nur echte Dateinamen mit Endung gelten als Projektdatei (F24/K1, 22.11.). Vorher galt jeder Schrägstrich als Pfad
# (Muster ``_PFAD``): „Was steht in meiner Notiz zu Bio/Chemie?“ wurde dadurch nicht als Notizfrage erkannt.
_DATEINAME = re.compile(
    r"\b[\w\-]+\.(?:py|pyw|js|ts|tsx|jsx|java|cs|cpp|hpp|c|h|go|rs|rb|php|html|css|scss|json|ya?ml|toml|ini|cfg|sql|sh|bat|ps1|md)\b"
)
_NOTIZWORT = r"[\w\-]*?(?:notiz\w*|mitschrift\w*|aufschrieb\w*|aufzeichnung\w*|lernzettel\w*|unterlage\w*|notes?)\b"
_EIGENE_NOTIZ = re.compile(
    rf"\b{_POSSESSIV}\s+(?:[\w\-]+\s+){{0,2}}?{_NOTIZWORT}"                    # meine (alte) Notiz, meinen Mathe-Notizen
    rf"|\b{_NOTIZWORT}\s+(?:[\w\-]+\s+){{0,3}}?(?:habe|hab|hatte)\s+ich\b"     # Welche Notizen habe ich …
    rf"|\b(?:habe|hab|hatte)\s+ich\s+(?:[\w\-]+\s+){{0,3}}?{_NOTIZWORT}"       # Habe ich eine Notiz …
    rf"|\bich\s+(?:habe|hab|hatte)\s+(?:[\w\-]+\s+){{0,3}}?{_NOTIZWORT}"       # Ich habe eine Notiz …
    rf"|\b{_NOTIZWORT}\s+(?:von\s+mir|in\s+dlive)\b"
    rf"|\bgespeichert\w*\s+{_NOTIZWORT}"
    r"|\b(?:(?:habe|hab|hatte)\s+ich|ich\s+(?:habe|hab|hatte))\s+(?:mir\s+)?(?:[\w\-]+\s+){0,5}?"
    r"(?:notiert|aufgeschrieben|mitgeschrieben|festgehalten)\b"
    rf"|\b{_NOTIZWORT}\s*[\"„“‚'][^\"„“‚'\n]{{2,80}}[\"“'‘]"                  # die Notiz „Mathe Formeln“
    r"|\b(?:my|our)\s+(?:[\w\-]+\s+){0,2}?notes?\b"
)
# Inhalt verlangt: Inhaltsfragen und Quellenbezug („aus/laut meiner Notiz“, „Was … in meiner Notiz …“).
_FRAGEWORT = r"(?:was|welche\w*|wie|wann|wer|warum|wieso|weshalb|wo)"
_NOTIZ_INHALTSFRAGE = re.compile(
    r"\bwas\s+(?:steht|stand|stehen|standen)\b"
    r"|\b(?:steht|stehen|stand|standen)\s+(?:[\w\-]+\s+){0,3}?(?:in|im|drin|darin)\b"
    r"|\binhalt\w*\b|\bworum\s+geht\w*\b|\bwovon\s+handel\w*\b|\bwas\s+(?:enthält|enthaelt|beinhaltet|behandelt)\b"
    r"|\bwas\s+(?:habe|hab|hatte)\s+ich\s+(?:mir\s+)?(?:[\w\-]+\s+){0,6}?"
    r"(?:geschrieben|notiert|aufgeschrieben|mitgeschrieben|festgehalten|vermerkt|eingetragen)\b"
    rf"|\b(?:aus|laut|gemäß|gemaess)\s+{_POSSESSIV}\s+(?:[\w\-]+\s+){{0,2}}?{_NOTIZWORT}"
    rf"|(?:^|[.!?;,]\s*){_FRAGEWORT}\b[^.!?;\n]{{0,80}}?\b(?:in|im)\s+{_POSSESSIV}\s+(?:[\w\-]+\s+){{0,2}}?{_NOTIZWORT}"
    r"|\bwhat(?:'s|\s+is)\s+in\s+(?:my|our)\s+notes?\b"
)
# Inhaltsverben zählen nur, wenn sich derselbe Satzteil auf eine Notiz bezieht („fasse sie zusammen“) – sonst
# würde „Ich habe eine Notiz zu Mathe, erkläre mir die p-q-Formel“ fälschlich zum Lesen zwingen.
_NOTIZ_INHALTSVERB = re.compile(
    r"\b(?:zusammenfass\w*|zusammenfassung\w*|fass\w*|lies|lese|lesen|vorles\w*|erkl(?:ä|ae)r\w*|auswert\w*"
    r"|werte\s+(?:[\w\-]+\s+){0,4}?aus|analysier\w*|zitier\w*|wiedergeb\w*|gib\s+(?:[\w\-]+\s+){0,4}?wieder"
    r"|summari[sz]e|read)\b"
)
_NOTIZ_IM_SATZTEIL = re.compile(
    rf"\b(?:die|der|den|dem|des|diese\w*)\s+(?:[\w\-]+\s+)?{_NOTIZWORT}|\b(?:sie|ihn|diese\w*|darin|drin|daraus)\b"
)
_SATZTEILE = re.compile(r"[.,;:!?\n]+|\s+(?:aber|sondern)\s+")
# Nur Titel: Suchen, Auflisten, „Welche Notizen habe ich …?“, „Gibt es eine Notiz …?“.
_NOTIZ_TITELFRAGE = re.compile(
    r"\b(?:such\w*|find\w*|durchsuch\w*|zeig\w*|list\w*|auflist\w*|öffne\w*|oeffne\w*|search|show)\b"
    rf"|\bwelche\w*\s+(?:[\w\-]+\s+){{0,2}}?{_NOTIZWORT}"
    rf"|\b(?:habe|hab|hatte)\s+ich\s+(?:[\w\-]+\s+){{0,3}}?{_NOTIZWORT}"
    rf"|\b{_NOTIZWORT}\s+(?:[\w\-]+\s+){{0,3}}?(?:habe|hab|hatte)\s+ich\b"
    rf"|\bgibt\s+es\s+(?:[\w\-]+\s+){{0,3}}?{_NOTIZWORT}"
    rf"|\bwie\s*viele\s+(?:[\w\-]+\s+){{0,2}}?{_NOTIZWORT}"
    r"|\bwo\s+(?:ist|sind|liegt|liegen|finde)\b"
    r"|\b(?:which|list)\s+(?:[\w\-]+\s+){0,2}?notes?\b|\bdo\s+i\s+have\b"
)
# Keine Notizfrage: verneint („ohne meine Notizen …“), eine NEUE Notiz anlegen oder eine andere DLive-Aktion
# (ToDo, Termin, Lernplan, Word-Datei – eigene Werkzeuge; kombinierte Aufträge sind nicht Teil von Stufe 1).
_NOTIZ_VERNEINT = re.compile(rf"\b(?:kein\w*|nicht|niemals|nie|ohne)\b[^.!?;,\n]{{0,40}}?{_NOTIZWORT}")
# „eine (neue) Notiz“ – höchstens ein Wort dazwischen und kein Possessiv: „Erstelle eine Zusammenfassung MEINER
# Notiz“ legt keine Notiz an, sondern verlangt ihren Inhalt.
_NEUE_NOTIZ = r"(?:eine?|neue\w*|als)\s+(?:(?!mein|unser)[\w\-]+\s+)?[\w\-]*?notiz\w*"
_NOTIZ_ANLEGEN = re.compile(
    rf"\b{_APP_VERB}\b(?:\s+[\w\-:\"„“]+){{0,3}}?\s+{_NEUE_NOTIZ}"
    rf"|\b{_NEUE_NOTIZ}\b(?:\s+[\w\-:\"„“]+){{0,6}}?\s+{_APP_VERB}\b"
    r"|^\s*notier\w*|\bnotiere?\s+(?:dir|mir|bitte)\b"
)
_ANDERES_APP_OBJEKT = (
    r"(?:todos?|to-?dos?|aufgabenliste|termin\w*|kalender\w*|kalendereintr\w*|erinnerung\w*|lernschritt\w*|lernplan\w*"
    r"|word-?datei\w*|word-?dokument\w*|docx)"
)
_ANDERE_APP_AKTION = re.compile(
    rf"\b{_APP_VERB}\b(?:\s+[\w\-:\"„“]+){{0,8}}?\s+{_ANDERES_APP_OBJEKT}\b"
    rf"|\b{_ANDERES_APP_OBJEKT}\b(?:\s+[\w\-:\"„“]+){{0,5}}?\s+{_APP_VERB}\b"
    r"|\berinner\w*\s+mich\b|\bin\s+meinen?\s+(?:kalender|lernplan|todo\w*)\b|\bauf\s+meine\s+(?:todo-?liste|liste)\b"
)


def notizabsicht(text: str) -> Notizabsicht | None:
    """Fragt die Anfrage nach dem INHALT eigener Notizen oder nur nach passenden Notizen (TITEL)? Sonst None.

    Bewusst nur ausdrückliche Signale: ohne Bezug auf eigene Notizen (mein…, „habe ich“, „von mir“ …) bleibt alles
    beim Alten. Inhalt hat Vorrang vor Titel („Suche meine Mitschrift … und fasse sie zusammen“ verlangt Inhalt).
    Genannte Dateinamen mit Endung (z. B. ``notes.md``) sind Projektdateien, keine DLive-Notizen; ein bloßer
    Schrägstrich („Bio/Chemie“) ist kein Pfad."""
    t = (text or "").lower()
    if not t.strip() or _DATEINAME.search(text or ""):
        return None
    # E26 Paket 1: Text an eine Notiz anhängen ist eine Bearbeitung, keine Frage – sonst entschiede der angehängte Text
    # („… hinzu: Die Ableitung zeigt …“ → „zeig“) über nur lesende Werkzeuge.
    if dlive_absicht.notiz_anhaengen(dlive_absicht.normalisieren(text)):
        return None
    # E26 Paket 2: „Lösche meine Notiz X“ ist ein Löschauftrag, keine Frage nach Notizen.
    if dlive_absicht.loeschen(dlive_absicht.normalisieren(text)) is not None:
        return None
    if _NOTIZ_VERNEINT.search(t) or _NOTIZ_ANLEGEN.search(t) or _ANDERE_APP_AKTION.search(t):
        return None
    if not _EIGENE_NOTIZ.search(t):
        return None
    if _NOTIZ_INHALTSFRAGE.search(t):
        return Notizabsicht.INHALT
    for satzteil in _SATZTEILE.split(t):
        if _NOTIZ_INHALTSVERB.search(satzteil) and (_EIGENE_NOTIZ.search(satzteil) or _NOTIZ_IM_SATZTEIL.search(satzteil)):
            return Notizabsicht.INHALT
    if _NOTIZ_TITELFRAGE.search(t):
        return Notizabsicht.TITEL
    return None

_AUFZAEHLUNG_EINLEITER = re.compile(
    r"\b(?:behandle\w*|berücksichtige\w*|beruecksichtige\w*|gehe\s+(?:\w+\s+)?(?:auf|ein)|erkläre\w*|erklaere\w*"
    r"|beschreibe\w*|vergleiche\w*|nenne\w*|thematisiere\w*|mit\s+(?:den\s+)?themen?|zu\s+den\s+themen?|cover|include)\b\s*:?\s*",
    re.IGNORECASE,
)
_ZUSATZLEISTUNG = re.compile(
    r"\b(?:erstelle|schreibe|ergänze|ergaenze|füge|fuege|mache|liefere|create|write|add)\s+(?:mir\s+)?"
    r"(?:außerdem|ausserdem|zusätzlich|zusaetzlich|auch|noch|also|additionally)\s+(?:eine?[nrs]?\s+)?([^.,;!?\n]+)",
    re.IGNORECASE,
)


# Form- und Längenvorgaben sind keine Teilaufgaben. P2.2-Probe 08.12.: „Erkläre mir in höchstens 8 Sätzen, wie die
# Photosynthese funktioniert“ ergab die Teile „mir in höchstens 8 Sätzen“ und „wie …“ – die Antwort galt dann als
# unvollständig, weil kein Abschnitt die Vorgabe „behandelte“.
_FORMATVORGABE = re.compile(
    r"(?:(?:mir|uns|bitte|kurz|knapp|einfach|ausführlich|ausfuehrlich)\s*)*"
    r"(?:(?:in|mit|auf)\s+(?:(?:höchstens|hoechstens|maximal|max\.?|mindestens|genau|etwa|ca\.?|rund|bis\s+zu|nur|knapp)\s+)?"
    r"(?:\d+|ein\w*|zwei|drei|vier|fünf|fuenf|sechs|sieben|acht|neun|zehn|wenigen?|kurzen?|einfachen?|eigenen?|deutscher|englischer)\s+"
    r"(?:sätze\w*|saetze\w*|satz|worte\w*|wörter\w*|woerter\w*|zeilen?|absätze\w*|absaetze\w*|absatz|stichpunkte\w*"
    r"|punkte\w*|abschnitte\w*|sprache|deutsch|englisch))?",
    re.IGNORECASE,
)


def _nur_formatvorgabe(stueck: str) -> bool:
    return bool(stueck.strip()) and _FORMATVORGABE.fullmatch(stueck.strip(" .:;!?")) is not None


def _treffer(muster: re.Pattern[str], text: str, anzahl: int = 3) -> list[str]:
    return list(dict.fromkeys(m.group(0).strip() for m in muster.finditer(text)))[:anzahl]


def genannte_pfade(text: str) -> list[str]:
    """Im Auftrag ausdrücklich genannte Pfade/Dateinamen – mit „/“, ohne führendes „./“ und ohne
    Satzzeichen am Ende, in Reihenfolge und ohne Doppelte (Grundlage der Prüfung „genannte Datei gelesen?“)."""
    pfade: list[str] = []
    for treffer in _PFAD.finditer(text or ""):
        pfad = treffer.group(0).replace("\\", "/").rstrip(".,;:")
        pfad = pfad[2:] if pfad.startswith("./") else pfad
        if pfad and pfad not in pfade:
            pfade.append(pfad)
    return pfade


_NUMMER = re.compile(r"(?:^|(?<=[\s,;:(]))(\d{1,2})[.)]\s+")
# Satzende: Punkt/Ausrufe-/Fragezeichen NICHT nach einer Ziffer („1. Punkt“ ist kein Satzende).
_SATZENDE = re.compile(r"(?<=[^\d\s][.!?])\s+|\n+")


def _nummerierte_punkte(text: str) -> list[str]:
    """Ausdrücklich nummerierte Punkte („1. A, 2. B …“ oder Zeilen „1) A“) – nur eine lückenlose Folge ab 1."""
    folge, erwartet = [], 1
    for treffer in _NUMMER.finditer(text):
        if int(treffer.group(1)) == erwartet:
            folge.append((treffer.start(), treffer.end()))
            erwartet += 1
    if len(folge) < 2:
        return []
    punkte = []
    for index, (_, ende) in enumerate(folge):
        bis = folge[index + 1][0] if index + 1 < len(folge) else len(text)
        punkt = _SATZENDE.split(text[ende:bis], maxsplit=1)[0].strip(" \t,;.")
        if punkt:
            punkte.append(punkt)
    return punkte


def teilaufgaben_erkennen(text: str) -> tuple[str, ...]:
    """Verlangte Teilthemen/-leistungen: nummerierte Punkte, Aufzählungen wie „Behandle A, B, C und D“
    und Zusatzleistungen wie „Erstelle außerdem X“. Grundlage der Vollständigkeitsprüfung.

    Formatvorgaben vor einem Doppelpunkt („Nenne jeweils in einer eigenen Zeile: …“) sind keine Teilaufgaben."""
    teile: list[str] = list(_nummerierte_punkte(text))
    for satz in _SATZENDE.split(text):
        treffer = _AUFZAEHLUNG_EINLEITER.search(satz)
        if treffer and not teile:
            rest = satz[treffer.end():].strip(" .:;!?")
            if ":" in rest:
                rest = rest.rsplit(":", 1)[1].strip(" .:;!?")
            stuecke = [s.strip() for s in re.split(r"[,;]", rest) if s.strip()]
            if stuecke:
                letzte = stuecke.pop()
                aufgeteilt = re.split(r"\s+(?:und|sowie|als\s+auch|and)\s+", letzte, maxsplit=1)
                if len(aufgeteilt) == 2 and aufgeteilt[0].rstrip().endswith("-"):
                    aufgeteilt = [letzte]                 # „Arbeits- und Lebensbedingungen“ ist EIN Teil
                stuecke.extend(s.strip() for s in aufgeteilt if s.strip())
            stuecke = [s for s in stuecke if not _nur_formatvorgabe(s)]
            if len(stuecke) >= 2:
                teile.extend(stuecke)
        for zusatz in _ZUSATZLEISTUNG.finditer(satz):
            teile.append(zusatz.group(1).strip())
    bereinigt = [t for t in (re.sub(r"\s+", " ", t).strip(" -") for t in teile) if 2 <= len(t) <= 120]
    return tuple(dict.fromkeys(bereinigt))[:12]


def klassifiziere(text: str) -> Aufgabenprofil:
    roh = text or ""
    t = roh.lower()                       # nicht casefold(): „ß“ bleibt erhalten
    gruende: list[str] = []
    teile = teilaufgaben_erkennen(roh)

    pfad = _treffer(_PFAD, roh)
    code_stark = _treffer(_CODE_STARK, t)
    code_schwach = _treffer(_CODE_SCHWACH, t)
    bezeichner = _treffer(_BEZEICHNER, roh)
    projektbezug = _treffer(_PROJEKTBEZUG, t)
    aendern = _treffer(_AENDERN, t)
    analysieren = _treffer(_ANALYSIEREN, t)
    fehler = _treffer(_FEHLER, t)
    suchen = _treffer(_SUCHEN, t)
    dateiobjekt = _treffer(_DATEIOBJEKT, t)
    besitz = _treffer(_BESITZ, t)
    lesen = _treffer(_LESEN_AUSWERTEN, t)
    recherche = _treffer(_RECHERCHE, t)
    lernen = _treffer(_LERNEN, t)
    app_aktion = [] if _APP_NEGATION.search(t) else _treffer(_APP_AKTION, t)

    projektname = _treffer(_PROJEKTNAME, t)
    if projektname and (fehler or analysieren or aendern) and (code_schwach or fehler):
        projektbezug = projektbezug + projektname
        code_stark = code_stark + projektname
    code_kontext = bool(code_stark or pfad or (code_schwach and (bezeichner or projektbezug)))
    projekt_konkret = bool(pfad or bezeichner or projektbezug)

    def profil(typ, werkzeuge, projekt, aenderung, suche, fehlt=None, notiz=None, schritte=()) -> Aufgabenprofil:
        return Aufgabenprofil(typ, werkzeuge, projekt, aenderung, suche, teile, fehlt, tuple(gruende), notiz,
                              tuple(schritte))

    # E26 Paket 3: mehrstufige DLive-Aufträge zuerst – jeder Teil ist für sich eine erkannte DLive-Absicht (dlive_absicht);
    # sonst bekäme z. B. „Lies meine Notiz X und lege daraus ToDos an“ nur die Notiz-Lesewerkzeuge.
    schritte = [] if (code_kontext or pfad) else dlive_absicht.schritte(roh)
    if schritte:
        gruende.append(f"Mehrstufiger DLive-Auftrag mit {len(schritte)} Schritten: " + "; ".join(s.art for s in schritte)
                       + " – erledigt erst, wenn jeder Schritt ausgeführt ist")
        return profil(Aufgabentyp.MEHRSTUFIG, True, False, False, any(s.art == "notiz_lesen" for s in schritte),
                      schritte=schritte)

    # F21: Fragen zu eigenen Notizen vor allem anderen – vorher landeten „Was steht in meiner Notiz …?“ und
    # „Welche Notizen habe ich …?“ als Wissensfrage ohne Werkzeuge beim Modell, das Inhalte erfand.
    absicht = notizabsicht(roh)
    if absicht is Notizabsicht.INHALT:
        gruende.append("Inhalt eigener Notizen verlangt – gilt nur mit erfolgreich gelesener Notiz als erfüllt")
        return profil(Aufgabentyp.DATEI_ANALYSE, True, False, False, True, notiz=absicht)
    if absicht is Notizabsicht.TITEL:
        gruende.append("Suche/Auflistung eigener Notizen – Titel genügen, Inhalte werden ohne Lesen nicht wiedergegeben")
        return profil(Aufgabentyp.DATEISUCHE, True, False, False, True, notiz=absicht)

    # E26 Paket 1: dieselbe Erkennung wie das Werkzeug-Routing (dlive_absicht). Übersichten vor den Aktionen –
    # „Welche ToDos muss ich noch machen?“ enthält ein Aktionsverb, ist aber eine Abfrage (vorher: Wissensfrage).
    normalisiert = dlive_absicht.normalisieren(roh)
    ohne_code = not (code_kontext or pfad)          # „Ändere im ToDo-Modul …“ ist Projektarbeit, keine DLive-Bearbeitung
    todos_gefragt, termine_gefragt = dlive_absicht.uebersicht(normalisiert) if ohne_code else (False, False)
    if todos_gefragt or termine_gefragt:
        was = " und ".join(name for name, ja in (("ToDos", todos_gefragt), ("Termine", termine_gefragt)) if ja)
        gruende.append(f"Übersicht eigener {was} verlangt – Antwort nur aus den DLive-Daten")
        return profil(Aufgabentyp.APP_ABFRAGE, True, False, False, False)

    if ohne_code and dlive_absicht.bearbeitung(normalisiert):
        # „Ändere das Datum des ToDos …“, „Benenne das ToDo … um“, „Ergänze meine Notiz … um …“ – vorher je nach Titel
        # Erklärung/Lernaufgabe ohne Werkzeuge. E26 Paket 2: VOR „mehrstufig“ geprüft – Wörter im Titel des Eintrags
        # zählen nicht als weitere Leistung („Hake das ToDo Bio lernen ab“ war wegen „lernen“ mehrstufig).
        gruende.append("Bearbeitung eines vorhandenen DLive-Eintrags (ändern, erledigen, löschen, an Notiz anhängen)")
        return profil(Aufgabentyp.APP_AKTION, True, False, False, False)
    if app_aktion and (lernen or code_kontext or (dateiobjekt and lesen)) and not (pfad and not lernen):
        gruende.append(f"DLive-Aktion ({', '.join(app_aktion)}) zusammen mit weiterer Leistung")
        return profil(Aufgabentyp.MEHRSTUFIG, True, code_kontext, False, bool(dateiobjekt))
    if app_aktion:
        gruende.append(f"DLive-Aktion erkannt: {', '.join(app_aktion)}")
        return profil(Aufgabentyp.APP_AKTION, True, False, False, False)

    if code_kontext:
        signale = ", ".join((pfad + code_stark + bezeichner)[:3]) or ", ".join(code_schwach[:2])
        if aendern and projekt_konkret:
            gruende.append(f"Änderung ({', '.join(aendern[:2])}) an konkretem Projektcode ({signale})")
            return profil(Aufgabentyp.PROJEKTAENDERUNG, True, True, True, True)
        if (analysieren or fehler) and projekt_konkret:
            gruende.append(f"Analyse/Fehlersuche ({', '.join((analysieren + fehler)[:2])}) im Projekt ({signale})")
            return profil(Aufgabentyp.PROJEKTANALYSE, True, True, False, True)
        gruende.append(f"Programmierbezug ({signale}) ohne Bezug auf konkrete Projektdateien")
        return profil(Aufgabentyp.CODING, False, False, False, False)

    if suchen and dateiobjekt and (besitz or "dlive" in t):
        gruende.append(f"Suche ({', '.join(suchen[:2])}) nach eigenen Dateien/Notizen ({', '.join(dateiobjekt[:2])})")
        return profil(Aufgabentyp.DATEISUCHE, True, False, False, True)
    if dateiobjekt and lesen and (besitz or pfad or re.search(r"[\"„“'][^\"„“']{2,80}[\"“']", roh)):
        gruende.append(f"Auswertung ({', '.join(lesen[:2])}) eigener Dateien/Notizen ({', '.join(dateiobjekt[:2])})")
        return profil(Aufgabentyp.DATEI_ANALYSE, True, False, False, True)
    if recherche:
        gruende.append(f"Recherche-Signal ({', '.join(recherche[:2])}); Jarvis hat keine Websuche – Antwort aus dem Modellwissen mit Hinweis")
        return profil(Aufgabentyp.RECHERCHE, False, False, False, False, fehlt="Websuche")
    if lernen:
        gruende.append(f"Lern-/Erklärsignal ({', '.join(lernen[:3])}); keine Projekt- oder Dateibezüge")
        return profil(Aufgabentyp.ERKLAERUNG_LERNEN, False, False, False, False)
    gruende.append("Frage ohne Projekt-, Datei- oder Aktionsbezug" if _FRAGE.search(t) else "Gespräch/Wissen ohne Projekt-, Datei- oder Aktionsbezug")
    return profil(Aufgabentyp.WISSENSFRAGE, False, False, False, False)
