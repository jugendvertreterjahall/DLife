"""Gemeinsame Steuerung für Jarvis-Läufe – dieselben Regeln für Chat und Coding-Agent.

* ``Grenzen``: Werkzeugaufrufe, Runden, Laufzeit, identische Wiederholungen, Validierungs- und
  Formatfehler, Fortsetzungen bei Token-Limit, Korrekturrunden – je Aufwandsstufe an EINER Stelle.
* ``inferenz_optionen``: Kontextfenster/Ausgabelänge passend zum Modell (Ollama ``num_ctx``/``num_predict``).
* Erkennung von Ablehnungen, unnötigen Rückfragen und unbelegten Erfolgsbehauptungen.
* Selbstkontrolle: Sind alle verlangten Teilaufgaben im Ergebnis erkennbar behandelt?
* ``direkt_beantworten``: Wissens-/Lernaufgaben ohne Werkzeuge vollständig beantworten – mit
  Fortsetzung bei Token-Limit, einer Korrekturrunde und ehrlichem Status.

Status-Begriffe (für Chat und Coding-Agent einheitlich):
* ``completed`` – die ursprüngliche Aufgabe ist nachweislich erfüllt.
* ``failed``    – versucht, aber nicht erfüllt (Ablehnung, unbehobene Werkzeugfehler, Grenzen erreicht,
                  unbelegte Behauptung, unvollständiges Ergebnis).
* ``blocked``   – darf/kann so nicht ausgeführt werden (fehlende Berechtigung, nicht freigegebenes
                  Werkzeug, abgelehnte Freigabe, fehlende Modell- oder Werkzeugfähigkeit).
* ``cancelled`` – vom Nutzer abgebrochen.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from src.infrastructure.ai.aufgaben_klassifikation import Aufgabenprofil, Aufgabentyp
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.tool_results import kuerzen

STATUS_ERFOLG = "completed"
STATUS_FEHLGESCHLAGEN = "failed"
STATUS_BLOCKIERT = "blocked"
STATUS_ABGEBROCHEN = "cancelled"


# ------------------------------------------------------------------ Grenzen
@dataclass(frozen=True, slots=True)
class Grenzen:
    chat_werkzeugaufrufe: int              # Werkzeugaufrufe je Chat-Aufgabe (inkl. beantworteter Wiederholungen)
    chat_max_dauer_s: float                # Gesamtdauer einer Chat-Aufgabe (zwischen Modellaufrufen geprüft)
    agent_runden: int                      # Modellrunden je Agentenphase (Coding-Agent)
    agent_werkzeugaufrufe: int             # Werkzeugaufrufe je Agentenphase
    agent_max_dauer_s: float               # Gesamtdauer eines Coding-Agentenlaufs
    max_identische_wiederholungen: int = 1  # so oft wird ein identischer Aufruf beantwortet (Ergebnis + Hinweis); danach Stopp
    max_validierungsfehler_je_werkzeug: int = 3   # danach ausdrücklicher Korrekturhinweis
    max_validierungsfehler_gesamt: int = 5        # danach kontrollierter Abbruch
    max_formatfehler: int = 2                     # unlesbare/nicht freigegebene Aufrufe, danach Abbruch
    max_fortsetzungen: int = 3                    # Fortsetzungen bei abgeschnittener Ausgabe (Token-Limit)
    max_korrekturen: int = 1                      # Korrekturrunde bei Ablehnung, unnötiger Rückfrage, unbelegter Behauptung


_GRENZEN = {
    EffortLevel.QUICK: Grenzen(4, 5 * 60, 5, 12, 10 * 60),
    EffortLevel.NORMAL: Grenzen(8, 10 * 60, 10, 24, 30 * 60),
    EffortLevel.EXPENSIVE: Grenzen(12, 20 * 60, 16, 40, 60 * 60),
    EffortLevel.MAXIMAL: Grenzen(16, 30 * 60, 24, 60, 90 * 60),
}


def grenzen_fuer(effort: EffortLevel) -> Grenzen:
    return _GRENZEN[effort]


# ------------------------------------------------------------------ Modell: Optionen und Fähigkeiten
def inferenz_optionen(modell: Any, effort: EffortLevel, *, lange_antwort: bool = False) -> dict[str, int]:
    """Kontextfenster und Ausgabelänge für Ollama. Ohne ``num_ctx`` nutzt Ollama oft nur 2048–4096
    Token – lange Verläufe und Werkzeugergebnisse wurden dann still abgeschnitten."""
    ziel_kontext = {EffortLevel.QUICK: 8192, EffortLevel.NORMAL: 16384, EffortLevel.EXPENSIVE: 32768, EffortLevel.MAXIMAL: 32768}[effort]
    ziel_ausgabe = {EffortLevel.QUICK: 2048, EffortLevel.NORMAL: 4096, EffortLevel.EXPENSIVE: 8192, EffortLevel.MAXIMAL: 8192}[effort]
    if lange_antwort:                      # Lernunterlagen u. Ä.: lieber weniger Fortsetzungen
        ziel_ausgabe = max(ziel_ausgabe, 6144)
    if unterstuetzt_denken(modell):
        # E20 P2 (J10/F20 Option b): Bei Denk-Modellen zählen die Denk-Token gegen num_predict. Live reichten 4096 für
        # Denkphase + Antwort nicht (Qwen3.5, Faktenaufgabe: 18.11. zweimal, 01.12. einmal leer am Limit; direkt über
        # die API ohne Jarvis-Prompt ~2900 Denk-Token). Die Reserve erhöht nur die Obergrenze – kürzere Antworten
        # bleiben gleich schnell; reicht auch sie nicht, wiederholt LocalAIManager.answer einmal ohne Denkphase.
        ziel_ausgabe += DENK_RESERVE
    kontext_modell = getattr(modell, "context_length", None) if modell is not None else None
    num_ctx = max(2048, min(ziel_kontext, kontext_modell or ziel_kontext))
    return {"num_ctx": num_ctx, "num_predict": min(ziel_ausgabe, max(1024, num_ctx // 2))}


DENK_RESERVE = 4096          # zusätzliche Ausgabe-Token für Denk-Modelle (E20 P2), begrenzt auf num_ctx // 2
DENKHINWEIS = ("Die Denkphase des Modells hat das Ausgabebudget aufgebraucht; die Antwort wurde ohne Denkphase neu "
               "erzeugt, und der Rest dieser Anfrage lief ohne Denkphase (schneller, möglicherweise weniger gründlich).")
_LAENGENGRENZE = frozenset({"length", "max_tokens", "max_output_tokens"})

# E26 P2.3 – Entscheidung aus der einmaligen P2.2-Auswertung (08.12.2026; Qwen3.5, Chatpfad, Aufwand NORMAL, 30 Paare):
# Fakten- und Erklärfragen ohne Denkphase rund 7× schneller (Median 54 → 8 s bzw. 102 → 15 s), Qualität innerhalb der
# eingefrorenen Grenzen (Halluzinationen genau an der Grenze); Werkzeugaufgaben ohne ausreichenden Laufzeitvorteil
# (0,58 > 0,5) → unverändert. Konservativ umgestellt wird nur das Gemessene: diese zwei Typen bei QUICK/NORMAL
# (QUICK zusätzlich, weil dort schon das Budget ohne Reserve kleiner ist als das 90. Perzentil der Denk-Ausgabe, 5018).
# EXPENSIVE/MAXIMAL bleiben gründlich (Nutzerwahl, nicht gemessen); alle anderen Typen unverändert.
_OHNE_DENKPHASE_TYPEN = frozenset({Aufgabentyp.WISSENSFRAGE, Aufgabentyp.ERKLAERUNG_LERNEN})
_OHNE_DENKPHASE_AUFWAND = frozenset({EffortLevel.QUICK, EffortLevel.NORMAL})


def denkphase_vorgabe(typ: Aufgabentyp | None, effort: EffortLevel) -> bool | None:
    """Start-Vorgabe für ``think`` je Aufgabentyp und Aufwand (E26 P2.3): ``False`` = von Anfang an ohne Denkphase,
    ``None`` = Modellstandard (Denkphase an, mit dem einmaligen Rückfall). Gilt nur für Denk-Modelle – ``think`` wird
    an andere Modelle nie gesendet."""
    return False if typ in _OHNE_DENKPHASE_TYPEN and effort in _OHNE_DENKPHASE_AUFWAND else None


def denkphase_erschoepft(antwort: dict[str, Any], *, denkmodell: bool | None, think: bool | None,
                         abgebrochen: bool = False) -> bool:
    """EINE Rückfall-Regel für Chat (``LocalAIManager.answer``) und Coding-Orchestrator (E20 P2 → E26 P2.5).

    True genau dann, wenn die Denkphase das ganze Ausgabebudget verbraucht hat: kein Antworttext, keine
    Werkzeugaufrufe, Ende an der Längengrenze, Denk-Modell laut Ollama, Denkphase nicht schon aus, kein Abbruch durch
    den Nutzer. Der Aufrufer fragt dann GENAU EINMAL ohne Denkphase (``think=False``) – keine Schleife."""
    nachricht = antwort.get("message")
    nachricht = nachricht if isinstance(nachricht, dict) else {}
    aufrufe = nachricht.get("tool_calls")
    return (
        not str(nachricht.get("content") or "").strip()
        and not (isinstance(aufrufe, list) and aufrufe)
        and str(antwort.get("done_reason") or "") in _LAENGENGRENZE
        and denkmodell is True and think is not False and not abgebrochen
    )


def unterstuetzt_werkzeuge(modell: Any) -> bool | None:
    """True/False laut Ollama-Metadaten (``capabilities`` aus ``/api/tags``), None wenn unbekannt."""
    faehigkeiten = tuple(getattr(modell, "ollama_capabilities", ()) or ()) if modell is not None else ()
    if not faehigkeiten:
        return None
    return "tools" in faehigkeiten


def unterstuetzt_denken(modell: Any) -> bool | None:
    """Denk-Modell laut Ollama-Metadaten (``capabilities`` enthält „thinking“, z. B. Qwen3.5, gemma4, deepseek-r1);
    None, wenn die Fähigkeiten unbekannt sind."""
    faehigkeiten = tuple(getattr(modell, "ollama_capabilities", ()) or ()) if modell is not None else ()
    if not faehigkeiten:
        return None
    return "thinking" in faehigkeiten


# ------------------------------------------------------------------ Antwortprüfungen
_ABLEHNUNG = re.compile(
    r"ich\s+(?:kann|könnte|koennte|darf)\s+(?:dir\s+|ihnen\s+)?(?:leider\s+)?(?:derzeit\s+|momentan\s+|aktuell\s+|hier\s+|so\s+)?"
    r"(?:keine|nicht|das\s+nicht|diese\s+aufgabe\s+nicht|dir\s+dabei\s+nicht)\b"
    r"|ich\s+bin\s+(?:mir\s+)?nicht\s+sicher,?\s+ob\s+ich"
    r"|(?:benötige|benoetige|brauche)\s+(?:ich\s+)?(?:noch\s+)?(?:mehr|weitere|zusätzliche|zusaetzliche)\s+(?:informationen|angaben|details)"
    r"|(?:habe|hätte|haette)\s+(?:ich\s+)?(?:derzeit\s+|leider\s+|momentan\s+)?keine\s+(?:freigegebenen\s+)?(?:werkzeuge|tools|möglichkeit|moeglichkeit|zugriff)"
    r"|nicht\s+in\s+der\s+lage"
    r"|als\s+(?:ki|sprachmodell|ai|assistent)\s+(?:kann|habe|bin|darf)\s+ich"
    r"|entschuldigung,?\s+aber\s+ich\s+kann"
    r"|i\s+(?:can(?:no|')t|am\s+(?:not\s+able|unable)|don'?t\s+have\s+(?:the\s+)?(?:ability|access|tools))|i'?m\s+unable",
    re.IGNORECASE,
)
_RUECKFRAGE = re.compile(
    r"möchtest\s+du|moechtest\s+du|willst\s+du|soll\s+ich|sollen\s+wir|welche[nrs]?\s+(?:thema|bereich|aspekt|details?|informationen|schwerpunkt)"
    r"|kannst\s+du\s+(?:mir\s+)?(?:sagen|genauer|mehr)|bitte\s+(?:gib|nenne|sag|teile)|could\s+you|would\s+you\s+like|do\s+you\s+want",
    re.IGNORECASE,
)
_PERSISTENTE_RESSOURCE = r"(?:todo|to[\s-]?do|aufgabe\s+in\s+(?:deiner|der)\s+liste|termin|kalendereintrag|kalender|notiz|datei|ordner|word-?dokument|dokument)"
_PERSISTENTE_AKTION = r"(?:gespeichert|angelegt|eingetragen|hinzugefügt|hinzugefuegt|gelöscht|geloescht|erstellt|abgelegt|created|saved|added|deleted)"
_PERSISTENZ_BEHAUPTUNG = re.compile(
    rf"\b{_PERSISTENTE_RESSOURCE}\b.{{0,60}}\b{_PERSISTENTE_AKTION}\b|\b{_PERSISTENTE_AKTION}\b.{{0,60}}\b{_PERSISTENTE_RESSOURCE}\b",
    re.IGNORECASE,
)
_VERNEINUNG = re.compile(r"\b(?:nicht|kein(?:e|en|em|er|es)?|nie|never|not|würde|wuerde|könnte|koennte|kannst|soll)\b", re.IGNORECASE)
_VERLAUFSBEZUG = re.compile(
    r"\b(?:das|dies|dazu|davon|darüber|darueber|daran|damit|es|sie|ihn|ihm|ihr|oben|vorhin|eben|letzte\w*|vorherige\w*"
    r"|weiter|fortsetzen|nochmal|noch\s+mal|genauer|ausführlicher|ausfuehrlicher|mehr\s+dazu|und\s+(?:was|wie|warum|wann|wer))\b",
    re.IGNORECASE,
)


_KI_NICHT_ERREICHBAR = ("ollamaerror", "api request failed", "failed to establish a new connection",
                        "max retries exceeded", "connection refused", "newconnectionerror", "connecterror",
                        "verbindung verweigert", "winerror 10061", "winerror 10049")


def verstaendlicher_chatfehler(meldung: str) -> str:
    """Text für den Chat, wenn eine Anfrage scheitert (E39, Offline-Prüfung 12.12.2026): Vorher stand dort der rohe
    Fehler („OllamaError: … HTTPConnectionPool …“). Ist die KI nicht erreichbar, sagt Jarvis das verständlich und
    nennt, was ohne KI weiter geht; andere Fehler bleiben unverändert (das Technische steht im Denkprotokoll)."""
    text = str(meldung or "")
    if any(teil in text.casefold() for teil in _KI_NICHT_ERREICHBAR):
        return ("Jarvis erreicht gerade keine KI: Der lokale KI-Dienst (Ollama) läuft nicht oder ist nicht erreichbar. "
                "Ohne KI gehen weiterhin feste Aufträge wie „Lege ein ToDo … an“, „Trag einen Termin … ein“ oder "
                "„Notiere: …“. Für freie Fragen bitte den KI-Dienst starten.")
    return f"Jarvis-Chat-Fehler: {text}"


def ist_ablehnung(text: str) -> bool:
    """Lehnt die Antwort die Aufgabe ab, statt sie zu erfüllen? Nur kurze Antworten zählen –
    ein langer Text mit einem vorsichtigen Satz ist keine Ablehnung."""
    inhalt = (text or "").strip()
    if not inhalt or len(inhalt) > 1500:
        return False
    return bool(_ABLEHNUNG.search(inhalt[:400]))


_ERLAUBNISFRAGE = re.compile(
    r"\b(?:kann|darf|soll|könnte|koennte|dürfte|duerfte)\s+ich\s+[^?\n]{0,90}?\b(?:lesen|analysieren|öffnen|oeffnen|ansehen"
    r"|anschauen|untersuchen|prüfen|pruefen|durchsuchen)\b[^?\n]{0,40}\?"
    r"|\b(?:benötige|benoetige|brauche)\s+ich\s+(?:den|die|das)\s+(?:code|quelltext|datei|dateien|inhalt)\b"
    r"|\b(?:may|can|shall)\s+i\s+[^?\n]{0,90}?\b(?:read|open|inspect|analy[sz]e|look\s+at)\b[^?\n]{0,40}\?",
    re.IGNORECASE,
)


def fragt_um_erlaubnis_statt_zu_lesen(text: str) -> bool:
    """„Kann ich den Code in … lesen?“ – obwohl lesende Werkzeuge freigegeben sind (live 17.11., llama3.2
    in der Projektanalyse: eine Suche, dann diese Rückfrage statt ``read_file``)."""
    return bool(_ERLAUBNISFRAGE.search(text or ""))


def ist_unnoetige_rueckfrage(antwort: str, aufgabe: str, profil: Aufgabenprofil) -> bool:
    """Bei hinreichend beschriebenen Lern-/Rechercheaufgaben ist eine bloße Rückfrage keine Erfüllung."""
    inhalt = (antwort or "").strip()
    if profil.typ not in {Aufgabentyp.ERKLAERUNG_LERNEN, Aufgabentyp.RECHERCHE} or len(aufgabe.split()) < 6:
        return False
    return len(inhalt) < 600 and inhalt.endswith("?") and bool(_RUECKFRAGE.search(inhalt))


def behauptet_persistente_aktion(text: str) -> bool:
    """Behauptet die Antwort, etwas in DLive gespeichert/angelegt zu haben? (Lerninhalte wie
    „der Lernplan, den ich erstellt habe“ zählen nicht – nur dauerhafte Daten wie ToDo, Termin, Datei.)"""
    for treffer in _PERSISTENZ_BEHAUPTUNG.finditer(text or ""):
        umgebung = text[max(0, treffer.start() - 40):treffer.end()]
        if not _VERNEINUNG.search(umgebung):
            return True
    return False


def bezieht_sich_auf_verlauf(text: str) -> bool:
    """Kurze Anschlussfragen („Und warum?“, „Erkläre das genauer“) brauchen den Gesprächsverlauf."""
    inhalt = (text or "").strip()
    return len(inhalt.split()) <= 14 and bool(_VERLAUFSBEZUG.search(inhalt))


_STOPPWOERTER = frozenset("""
der die das den dem des ein eine einen einem einer eines und oder sowie als auch mit von vom zu zum zur im in am an auf
aus bei für fuer über ueber unter nach vor während waehrend durch gegen ohne um wie was wer wo warum sehr mehr alle
verschiedenen verschiedene verschiedener jeweilige jeweiligen einzelne einzelnen wichtigsten wichtige wichtigen
vollständige vollstaendige anspruchsvolle anspruchsvollen ausführliche ausfuehrliche kurze kurzen gute guten
""".split())


def _stichwortstaemme(teil: str) -> list[str]:
    """Leitwörter einer Teilaufgabe – deterministisch: Abkürzungen (SPD, ADAV) vor Substantiven
    (großgeschrieben) vor sonstigen langen Wörtern; je Gruppe die längeren zuerst, bei Gleichstand
    die frühere Stelle. Höchstens drei; ein Treffer genügt (bewusst nachsichtig)."""
    kandidaten = []
    for index, roh in enumerate(re.findall(r"[A-Za-zÄÖÜäöüß][\wÄÖÜäöüß\-]*", teil)):
        wort = roh.strip("-")
        klein = wort.lower()
        if not wort or klein in _STOPPWOERTER:
            continue
        if len(wort) >= 2 and wort.isupper():
            rang = 0
        elif wort[0].isupper() and len(wort) >= 4:
            rang = 1
        elif len(wort) >= 5:
            rang = 2
        else:
            continue
        kandidaten.append((rang, -len(wort), index, klein))
    staemme = []
    for rang, _, _, klein in sorted(kandidaten)[:3]:
        stamm = klein if rang == 0 or len(klein) <= 5 else klein[:max(4, min(7, len(klein) - 2))]
        if stamm not in staemme:
            staemme.append(stamm)
    return staemme


def fehlende_teilaufgaben(antwort: str, teilaufgaben: tuple[str, ...] | list[str]) -> list[str]:
    """Teilaufgaben, von denen keines der Leitwörter im Ergebnis vorkommt (bewusst nachsichtig:
    ein Treffer genügt – geprüft wird, ob ein verlangter Teil offensichtlich FEHLT)."""
    text = (antwort or "").lower()
    fehlend = []
    for teil in teilaufgaben:
        staemme = _stichwortstaemme(teil)
        if staemme and not any(stamm in text for stamm in staemme):
            fehlend.append(teil)
    return fehlend


def werkzeugergebnis_text(ergebnis: dict[str, Any], max_zeichen: int = 6000) -> str:
    """Werkzeugergebnis für den Modellkontext: gültiges JSON, Status und Fehler zuerst, großes
    Ergebnis in der Mitte gekürzt (vorher schnitt der Verlauf den ANFANG ab – samt success/error)."""
    vorne = ("success", "status", "tool", "error", "hinweise", "deduplicated", "message")
    geordnet = {k: ergebnis[k] for k in vorne if k in ergebnis}
    geordnet.update({k: v for k, v in ergebnis.items() if k not in geordnet})
    text = json.dumps(geordnet, ensure_ascii=False, default=str)
    if len(text) <= max_zeichen or "result" not in geordnet:
        return text if len(text) <= max_zeichen else kuerzen(text, max_zeichen)
    roh = json.dumps(geordnet["result"], ensure_ascii=False, default=str)
    geordnet["result"] = kuerzen(roh, max(400, max_zeichen - (len(text) - len(roh)) - 200))
    geordnet["result_gekuerzt"] = True
    return json.dumps(geordnet, ensure_ascii=False, default=str)


# ------------------------------------------------------------------ Texte für Korrekturrunden
KORREKTUR_DIREKT = (
    "Deine letzte Antwort hat die Aufgabe nicht erfüllt ({grund}). Diese Aufgabe brauchst du weder Werkzeuge noch "
    "Dateien: Sie ist vollständig aus deinem eigenen Wissen lösbar. Stelle keine Rückfrage und lehne nicht ab. "
    "Liefere jetzt das vollständige Ergebnis zur ursprünglichen Aufgabe (siehe oben). Triff fehlende Annahmen selbst "
    "und kennzeichne sie kurz."
)
FORTSETZUNG = (
    "Deine Antwort wurde wegen der Längenbegrenzung abgeschnitten. Setze GENAU an der Stelle fort, an der sie endet – "
    "ohne Wiederholung und ohne Einleitung."
)
ERGAENZUNG = (
    "Selbstkontrolle: Diese verlangten Teile fehlen noch oder sind nicht erkennbar behandelt: {teile}. "
    "Ergänze jetzt genau diese Teile vollständig, jeweils mit eigener Überschrift."
)
KEINE_WERKZEUGE = (
    "Für diese Anfrage ist kein Werkzeug freigegeben, und es wurde nichts ausgeführt. Rufe kein Werkzeug auf und "
    "schreibe keine Werkzeugaufrufe in den Text. Behaupte nicht, etwas gespeichert oder angelegt zu haben. "
    "Antworte jetzt direkt auf die ursprüngliche Nachricht."
)
FORTSETZEN_NACH_WERKZEUGEN = (
    "Setze die ursprüngliche Aufgabe (siehe oben) mit den tatsächlichen Werkzeugergebnissen fort. Wiederhole keine "
    "erfolgreichen oder identisch fehlgeschlagenen Aufrufe. Korrigiere behebbare Fehler anhand der Fehlermeldung. "
    "Ist die Aufgabe erledigt, antworte mit dem Ergebnis; nenne nicht behebbare Fehler ehrlich."
)
UNBELEGTE_BEHAUPTUNG = (
    "Du hast behauptet, eine Aktion ausgeführt zu haben, aber kein Werkzeug war dafür erfolgreich. Rufe jetzt das "
    "passende freigegebene Werkzeug auf – oder sage ehrlich, dass die Aktion nicht ausgeführt wurde."
)
ABLEHNUNG_BEI_AKTION = (
    "Für diese Aufgabe sind passende Werkzeuge freigegeben (siehe Werkzeugliste). Nutze sie jetzt, statt abzulehnen; "
    "nenne nur echte Fehler aus Werkzeugergebnissen."
)
ABSCHLUSS_OHNE_WERKZEUGE = (
    "Wiederholter identischer Werkzeugaufruf gestoppt: Das Ergebnis liegt oben bereits vor. Rufe keine Werkzeuge mehr "
    "auf und beantworte die ursprüngliche Aufgabe jetzt mit den vorhandenen Ergebnissen."
)
# F14 (Nutzerentscheidung 17.11.): Nach einem Wiederholungsstopp in einem Änderungsauftrag OHNE bisherige
# Änderung bekommt das Modell genau eine Korrekturrunde MIT Werkzeugen (vorher: Abschluss ohne Werkzeuge →
# die nötige Änderung war unmöglich; häufigste E2E-Fehlerursache). Identische Aufrufe bleiben gesperrt.
KORREKTUR_NACH_WIEDERHOLUNG = (
    "Stop repeating {werkzeug} with identical arguments: its result is already shown above and it will not be "
    "executed again. No file has been changed yet, but the ORIGINAL task requires a change. Apply it now with "
    "apply_text_edit (old_text must match the current file content shown above) or create_file, then continue. "
    "If the change is impossible, state the concrete reason. Do not claim a change that no tool result confirms."
)
KORREKTUR_OHNE_AENDERUNG = (
    "You answered without changing any file, but the ORIGINAL task requires a change and no tool result shows one. "
    "Do not describe or claim the change: apply it now with apply_text_edit (old_text must match the current file "
    "content; read the file first if you do not have it) or create_file. If the current file already fulfils the "
    "task, quote the exact current lines from a read_file result that prove it."
)
KORREKTUR_NACH_WIEDERHOLUNG_CHAT = (
    "Du hast {werkzeug} erneut mit identischen Argumenten aufgerufen – das Ergebnis steht oben und wird nicht noch "
    "einmal ausgeführt. Die verlangte Aktion ist noch NICHT ausgeführt. Rufe jetzt das passende Werkzeug für die "
    "Aktion auf (mit den Angaben aus den Ergebnissen oben) oder sage ehrlich, warum es nicht geht. Wiederhole keine "
    "identischen Aufrufe und behaupte nichts, was kein Werkzeugergebnis bestätigt."
)
KORREKTUR_ANALYSE = (
    "Your analysis does not yet fulfil the ORIGINAL task ({grund}). The read-only tools are already approved: do not "
    "ask for permission and do not ask the user questions. {lesen}Then answer the original task with concrete "
    "evidence (files, functions, line references) from the tool results."
)
# F21 Stufe 1 (Freigabe des Nutzers 21.11.): Inhalt einer eigenen Notiz verlangt, aber read_note gar nicht versucht.
# Die eigentliche Absicherung ist technisch (quellenbindung.py) – dieser Text ist nur die eine Korrekturrunde.
KORREKTUR_NOTIZ_NICHT_GELESEN = (
    "Gefragt ist der INHALT einer eigenen Notiz des Nutzers, aber in diesem Lauf wurde noch keine Notiz mit read_note "
    "gelesen. Gib keine Notizinhalte wieder, die nicht in einem erfolgreichen read_note-Ergebnis stehen – weder aus "
    "Titeln noch aus deinem Wissen. Suche die Notiz mit search_notes und lies sie mit read_note. Gelingt das nicht, "
    "sage ehrlich, dass du den Inhalt nicht lesen konntest."
)
# E26 Paket 1b (live 08.12., qwen2.5:7b): „Verschiebe das ToDo Chemie auf Freitag“ → „Möchtest du die ID jetzt eingeben,
# oder soll ich versuchen, sie zu finden?“ – eine Rückfrage, OHNE vorher ein Werkzeug zu benutzen, galt als erledigt.
KORREKTUR_RUECKFRAGE_OHNE_WERKZEUG = (
    "Du hast eine Rückfrage gestellt, ohne vorher ein Werkzeug zu benutzen. IDs und vorhandene Einträge kennt der "
    "Nutzer nicht – ermittle sie selbst mit den freigegebenen Werkzeugen (zum Beispiel suchen oder auflisten) und führe "
    "die Aufgabe dann aus. Frage nur nach, wenn eine Angabe fehlt, die kein Werkzeug liefern kann."
)
# E26 Paket 2 (live 08.12., Qwen3.5): „Lösche das ToDo Einkaufen“ → gesucht, dann „Möchtest du es jetzt endgültig löschen?“
# – eine eigene Rückbestätigung des Modells galt als erledigt; vor dem Löschen fragt DLive aber selbst (Dialog).
KORREKTUR_KEINE_RUECKBESTAETIGUNG = (
    "Frage nicht noch einmal nach: Der Nutzer hat die Aktion bereits ausdrücklich verlangt, und vor dem Löschen zeigt "
    "DLive selbst einen Bestätigungsdialog. Führe die Aktion jetzt mit dem passenden Werkzeug und der ID aus dem "
    "Suchergebnis aus. Gibt es keinen passenden Eintrag, sage das ehrlich."
)
# E26 Paket 3: mehrstufiger Auftrag, aber noch nicht alle Schritte ausgeführt.
KORREKTUR_SCHRITTE_OFFEN = (
    "Der Auftrag besteht aus mehreren Schritten. Noch NICHT erledigt: {offen}. Führe diese Schritte jetzt mit den "
    "passenden Werkzeugen aus (IDs aus den Suchergebnissen). Behaupte nichts, was kein Werkzeugergebnis bestätigt; ist "
    "ein Schritt unmöglich, sage ehrlich, warum."
)
KORREKTUR_AKTION_AUSSTEHEND = (
    "Die Aufgabe verlangt eine Änderung in DLive (zum Beispiel ein ToDo als erledigt markieren), und diese Änderung "
    "ist noch NICHT ausgeführt – bisher wurde nur gesucht oder gelesen. Führe sie jetzt mit dem passenden Werkzeug aus "
    "und verwende die ID aus dem Suchergebnis. Hat die Suche nichts Passendes gefunden, sage das ehrlich: rate keine "
    "ID und behaupte keine Ausführung."
)


# ------------------------------------------------------------------ Direktes Beantworten
@dataclass(slots=True)
class Antwortteil:
    text: str
    abbruchgrund: str | None = None        # Ollama ``done_reason``: "stop", "length", …
    modell: str = ""
    hinweis: str = ""                      # z. B. DENKHINWEIS – erscheint einmal in den Hinweisen des Ergebnisses


@dataclass(slots=True)
class DirektErgebnis:
    text: str
    status: str
    modell: str
    runden: int
    hinweise: list[str] = field(default_factory=list)
    fehler: list[dict[str, Any]] = field(default_factory=list)
    selbstkontrolle: dict[str, Any] = field(default_factory=dict)


def _verbinden(bisher: str, neu: str) -> str:
    neu = neu.strip("\n")
    if not bisher:
        return neu
    # Beginnt die Fortsetzung den abgebrochenen Abschnitt NEU (live 17.11., llama3.2: „**VI. Wirksamkeit …**“ samt
    # Text ein zweites Mal), ersetzt die neue, vollständige Fassung die abgebrochene, statt sie zu verdoppeln.
    # Bewusst streng: nur bei wörtlich gleichen ersten 120 Zeichen an einem Zeilenanfang im letzten Textteil.
    kopf = neu.lstrip()[:120]
    if len(kopf) >= 40:
        pos = bisher.rfind(kopf, max(0, len(bisher) - 6000))
        if pos != -1:
            zeilenanfang = bisher.rfind("\n", 0, pos) + 1
            if not bisher[zeilenanfang:pos].strip():
                return bisher[:zeilenanfang] + neu
    trenner = "" if bisher.endswith(("\n", " ")) or neu.startswith((" ", "\n")) else ("\n" if bisher.rstrip().endswith((".", ":", "!", "?", "|")) else " ")
    return bisher + trenner + neu


def direkt_beantworten(
    senden: Callable[[str, list[dict[str, str]]], Antwortteil],
    aufgabe: str,
    profil: Aufgabenprofil,
    grenzen: Grenzen,
    zeit_abgelaufen: Callable[[], bool] = lambda: False,
) -> DirektErgebnis:
    """Beantwortet eine Aufgabe ohne Werkzeuge vollständig.

    ``senden(prompt, zusatzverlauf)`` schickt die ursprüngliche Aufgabe (wenn ``prompt == aufgabe``) bzw.
    die Aufgabe + ``zusatzverlauf`` + ``prompt`` an das Modell und liefert ein ``Antwortteil``.
    Ablauf: Antwort → bei Ablehnung/unnötiger Rückfrage/leer genau eine Korrekturrunde → Fortsetzungen
    bei Token-Limit → Selbstkontrolle der Teilaufgaben (eine Ergänzungsrunde) → ehrlicher Status.
    ``zeit_abgelaufen`` wird vor jeder WEITEREN Modellrunde geprüft (Laufzeitgrenze, wie in der Werkzeugschleife):
    Ist die Zeit um, startet keine weitere Runde; was fehlt, wird als unvollständig gemeldet.
    """
    hinweise: list[str] = []
    zeitlimit = {"erreicht": False}
    def anfrage(prompt: str, zusatz: list[dict[str, str]]) -> Antwortteil:
        """``senden`` plus Übernahme eines Hinweises des Antwortteils (z. B. Denkphase übersprungen), je Text einmal."""
        teil = senden(prompt, zusatz)
        if getattr(teil, "hinweis", "") and teil.hinweis not in hinweise:
            hinweise.append(teil.hinweis)
        return teil

    def weitere_runde_erlaubt() -> bool:
        # Nur aufgerufen, wenn eine weitere Runde tatsächlich nötig wäre (Kurzschluss in den Bedingungen).
        if zeit_abgelaufen():
            zeitlimit["erreicht"] = True
            return False
        return True

    def zeitfehler() -> list[dict[str, Any]]:
        if not zeitlimit["erreicht"]:
            return []
        hinweise.append("Zeitlimit der Aufwandsstufe erreicht: keine weitere Modellrunde gestartet.")
        return [{"type": "TIME_LIMIT", "message": "Zeitlimit erreicht, bevor die Antwort vervollständigt werden konnte."}]

    teil = anfrage(aufgabe, [])
    text, modell, runden = teil.text.strip(), teil.modell, 1

    def mangel(inhalt: str) -> str | None:
        if not inhalt.strip():
            return "leere Antwort"
        if ist_ablehnung(inhalt):
            return "Ablehnung statt Ergebnis"
        if ist_unnoetige_rueckfrage(inhalt, aufgabe, profil):
            return "Rückfrage statt Ergebnis"
        return None

    grund = mangel(text)
    korrekturen = 0
    while grund and korrekturen < grenzen.max_korrekturen and weitere_runde_erlaubt():
        hinweise.append(f"Korrekturrunde: {grund}.")
        teil = anfrage(KORREKTUR_DIREKT.format(grund=grund), [{"role": "assistant", "content": text or "(keine Antwort)"}])
        text, modell, runden, korrekturen = teil.text.strip(), teil.modell or modell, runden + 1, korrekturen + 1
        grund = mangel(text)
    if grund:
        nachsatz = "Korrekturrunde wegen Zeitlimit nicht mehr gestartet" if zeitlimit["erreicht"] else "auch nach Korrekturrunde"
        hinweise.append(f"Aufgabe nicht erfüllt: {grund}, {nachsatz}.")
        return DirektErgebnis(
            text=text or "Jarvis hat keine verwertbare Antwort geliefert.", status=STATUS_FEHLGESCHLAGEN, modell=modell,
            runden=runden, hinweise=hinweise,
            fehler=[{"type": "TASK_NOT_FULFILLED", "message": f"Das Modell hat die Aufgabe nicht erfüllt ({grund})."}] + zeitfehler(),
        )

    def fortsetzen(bisher: str, letzter: Antwortteil) -> tuple[str, Antwortteil, int]:
        anzahl = 0
        while letzter.abbruchgrund == "length" and anzahl < grenzen.max_fortsetzungen and weitere_runde_erlaubt():
            letzter = anfrage(FORTSETZUNG, [{"role": "assistant", "content": bisher}])
            bisher = _verbinden(bisher, letzter.text)
            anzahl += 1
        return bisher, letzter, anzahl

    text, teil, fortsetzungen = fortsetzen(text, teil)
    runden += fortsetzungen
    if fortsetzungen:
        hinweise.append(f"Ausgabe am Token-Limit: in {fortsetzungen + 1} zusammenhängenden Abschnitten erstellt.")

    fehlend = fehlende_teilaufgaben(text, profil.teilaufgaben)
    if fehlend and teil.abbruchgrund != "length" and weitere_runde_erlaubt():
        hinweise.append("Selbstkontrolle: fehlende Teile ergänzt – " + "; ".join(fehlend))
        ergaenzung = anfrage(ERGAENZUNG.format(teile="; ".join(fehlend)), [{"role": "assistant", "content": text}])
        zusatz, teil, weitere = fortsetzen(ergaenzung.text.strip(), ergaenzung)
        text, runden = text.rstrip() + "\n\n" + zusatz, runden + 1 + weitere
        fehlend = fehlende_teilaufgaben(text, profil.teilaufgaben)

    abgeschnitten = teil.abbruchgrund == "length"
    selbstkontrolle = {
        "teilaufgaben": list(profil.teilaufgaben), "fehlend": fehlend, "abgeschnitten": abgeschnitten,
        "geprueft": bool(profil.teilaufgaben),
    }
    fehler: list[dict[str, Any]] = []
    if abgeschnitten:
        fehler.append({"type": "OUTPUT_TRUNCATED", "message": f"Ausgabe nach {grenzen.max_fortsetzungen} Fortsetzungen weiterhin abgeschnitten."})
    if fehlend:
        fehler.append({"type": "INCOMPLETE", "message": "Nicht erkennbar behandelt: " + "; ".join(fehlend)})
    fehler += zeitfehler()
    if profil.fehlende_faehigkeit:
        hinweise.append(f"Ohne {profil.fehlende_faehigkeit}: Antwort beruht auf dem Modellwissen, aktuelle Angaben bitte prüfen.")
    return DirektErgebnis(
        text=text, status=STATUS_FEHLGESCHLAGEN if fehler else STATUS_ERFOLG, modell=modell, runden=runden,
        hinweise=hinweise, fehler=fehler, selbstkontrolle=selbstkontrolle,
    )


# ------------------------------------------------------------------ Werkzeug-Kategorien (DLive-Chat)
SCHREIBWERKZEUGE = frozenset({
    "create_todo", "complete_todo", "create_note", "create_file", "create_calendar_event", "add_learning_steps",
    "update_todo", "append_to_note",   # E26 Paket 1
    "update_appointment", "delete_todo", "delete_appointment", "delete_note",   # E26 Paket 2
    "complete_appointment",                                                      # Phase 0, 10.12.2026
    "click", "type",
})
# Nur lesende Übersichten (E26 Paket 1): ihr Ergebnistext wird bei einer DLive-Abfrage unverändert angezeigt.
UEBERSICHTSWERKZEUGE = frozenset({"list_todos", "list_appointments"})
# Fehlerarten, die keine Modellkorrektur beheben kann: Berechtigung, Sperre, abgelehnte Bestätigung.
# (NOT_CONFIRMED/NOT_PERMITTED kommen aus tool_registry.freigabe, USER_REJECTED aus coding_tools.)
BLOCKIERENDE_FEHLER = frozenset({
    "PERMISSION_DENIED", "NOT_PERMITTED", "NOT_CONFIRMED", "TOOL_NOT_ALLOWED", "USER_REJECTED", "REJECTED",
})
