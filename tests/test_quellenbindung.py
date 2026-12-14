"""F21 Stufe 1 – Quellenbindung für Jarvis-Antworten über eigene Notizen (Freigabe des Nutzers 21.11.2026).

Nachweisarten – bewusst getrennt:
* LOGIK: Klassifikation, Werkzeug-Routing, Quellenbuch, Systemprompt – ohne Modell.
* MOCK: Attrappen-Modell (vorbereitete Antworten) und simulierte Werkzeugergebnisse. Auch der positive Fall
  „Notiz erfolgreich gelesen“ ist ausdrücklich ein MOCK-Test: Im echten Betrieb kann ``read_note`` derzeit nicht
  gelingen, weil die Notizsuche nur Titel und keine IDs liefert (J11, vom Nutzer zurückgestellt).
* ECHTE WERKZEUGE: ``DLiveInternalTools`` auf der Wegwerf-Notizdatenbank aus ``conftest.py``; das Modell ist eine
  Attrappe. Zeigt das heutige Verhalten mit J11: Lesen scheitert, Jarvis meldet das ehrlich.
Keine echten Nutzerdaten, kein Ollama. Live-Läufe mit echten Modellen stehen im Handoff (§9.10), nicht hier.
Ergänzt durch F24 (22.11.): Quellenlage und Kopfzeilen (B1–B4), Schrägstrich-Fragen (K1), Gleichlauf von Erkennung
und Routing (K2), Coding-Modus mit Projektbezug (K3).
"""
from __future__ import annotations

import hashlib
import queue
import threading
from types import SimpleNamespace

import pytest

from src.application.services.coding_agent_session import CodingAgentSession
from src.application.services.note_service import NoteDTO, NoteService
from src.infrastructure.ai.agentensteuerung import ABLEHNUNG_BEI_AKTION, KORREKTUR_NOTIZ_NICHT_GELESEN
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp, Notizabsicht, klassifiziere, notizabsicht
from src.infrastructure.ai.coding_orchestrator import CodingOrchestrator
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.quellenbindung import (
    BELEG_GELESEN,
    BELEG_NICHT_GELESEN,
    BELEG_NUR_TITEL,
    Quellenbuch,
    suchtreffer,
)
from src.infrastructure.ai.repository_workspace import RepositoryWorkspace
from src.infrastructure.ai.system_context import build_system_prompt

INHALT_FRAGE = "Was steht in meiner Notiz zur Industrialisierung?"
TITEL_FRAGE = "Welche Notizen habe ich zu Mathe?"
NOTIZTEXT = ("Geschichte, Stunde vom 12.03.: Weberaufstand 1844 in Schlesien. "
             "Hausaufgabe: Quelle M4 auf Seite 87 auswerten.")
ERFUNDEN = "Hier ist der Inhalt deiner Mitschrift: Die Hausaufgabe ist Kapitel 2, Seite 56–60."

GEFUNDEN = {"success": True, "status": "success", "result": "Found notes: Mitschrift Industrialisierung"}
NICHTS_GEFUNDEN = {"success": True, "status": "success", "result": "No matching notes found."}
SUCHE_FEHLER = {"success": False, "status": "failed", "result": None,
                "error": {"type": "INVALID_ARGUMENT", "message": "Parameter 'query' fehlt", "recoverable": True}}
GELESEN = {"success": True, "status": "success", "result": NOTIZTEXT}
ID_UNBEKANNT = {"success": False, "status": "failed", "result": None, "error": {
    "type": "NOT_FOUND", "recoverable": True,
    "message": "Note Mitschrift Industrialisierung was not found. note_id must be an id from the search_notes results"}}


# ------------------------------------------------------------------ Hilfen (wie in test_jarvis_agent_core)
def _sitzung(runtime):
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.runtime = runtime
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}
    session.pending_direct_action = None
    return session


def _chat(frage, runtime, executor):
    session = _sitzung(runtime)
    session._run_chat(frage, EffortLevel.NORMAL, "fake", [], executor, threading.Event())
    nachrichten = []
    while not session.messages.empty():
        nachrichten.append(session.messages.get_nowait())
    return next(n.payload for n in nachrichten if n.kind == "chat_completed")


def _antwort(text="", calls=()):
    calls = list(calls)
    nachricht = {"role": "assistant", "content": text, "tool_calls": calls} if calls else None
    return SimpleNamespace(text=text, model="fake", tool_calls=tuple(calls), assistant_message=nachricht, abbruchgrund=None)


def _aufruf(name, argumente, nummer=1):
    return {"id": f"call-{nummer}", "type": "function", "function": {"name": name, "arguments": argumente}}


class Skript:
    """Attrappen-Modell: liefert vorbereitete Antworten der Reihe nach (die letzte wiederholt sich)."""

    def __init__(self, *antworten):
        self.antworten = list(antworten)
        self.anfragen = []

    def answer(self, question, **kwargs):
        self.anfragen.append({"question": question, **kwargs})
        return self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]

    def korrekturen(self, text=KORREKTUR_NOTIZ_NICHT_GELESEN):
        return sum(1 for anfrage in self.anfragen if anfrage["question"] == text)


def _executor(frage, ergebnisse, aufgerufen=None):
    """Simulierte Werkzeugergebnisse (MOCK) – angeboten werden die echten Schemas des Routings für ``frage``."""
    aufgerufen = [] if aufgerufen is None else aufgerufen

    def executor(name, argumente):
        aufgerufen.append((name, dict(argumente)))
        ergebnis = ergebnisse(name, argumente)
        return ergebnis if not isinstance(ergebnis, dict) else {"tool": name, "arguments": argumente, **ergebnis}
    executor.tool_schemas = DLiveInternalTools().tool_schemas_for_request(frage)
    executor.direct_intent = None
    return executor


# ================================================================== LOGIK: Erkennung und Routing
@pytest.mark.parametrize("frage, typ, absicht", [
    # die vier Formulierungen der Messung vom 21.11.
    ("Was steht in meiner Notiz zur Industrialisierung?", Aufgabentyp.DATEI_ANALYSE, Notizabsicht.INHALT),
    ("Welche Notizen habe ich zu Mathe?", Aufgabentyp.DATEISUCHE, Notizabsicht.TITEL),
    ("Fasse meine Notiz Industrialisierung zusammen", Aufgabentyp.DATEI_ANALYSE, Notizabsicht.INHALT),
    ("Suche meine Mitschrift zur Industrialisierung.", Aufgabentyp.DATEISUCHE, Notizabsicht.TITEL),
    # Suche + Inhalt: vorher „Dateisuche“, bei der eine erfolgreiche Suche schon als erfüllt galt
    ("Suche meine Mitschrift zur Industrialisierung und fasse sie kurz zusammen. Was ist die Hausaufgabe?",
     Aufgabentyp.DATEI_ANALYSE, Notizabsicht.INHALT),
])
def test_problemformulierungen_werden_notizaufgaben_mit_notizwerkzeugen(frage, typ, absicht):
    profil = klassifiziere(frage)
    assert (profil.typ, profil.notizabsicht) == (typ, absicht), profil.gruende
    assert profil.als_dict()["notizabsicht"] == absicht.value
    schemas = DLiveInternalTools().tool_schemas_for_request(frage)
    assert {s["function"]["name"] for s in schemas} == {"search_notes", "read_note"}


NOTIZFRAGEN = [
    ("Lies mir meine Notiz Einkaufsliste vor", Notizabsicht.INHALT),
    ("Was habe ich mir zu Bismarck notiert?", Notizabsicht.INHALT),
    ("Welche Formeln stehen in meiner Mathe-Notiz?", Notizabsicht.INHALT),
    ("Was ist die Hausaufgabe in meiner Mitschrift?", Notizabsicht.INHALT),
    ("Wann war laut meinen Notizen der Weberaufstand?", Notizabsicht.INHALT),
    ("Ich habe eine Notiz zur Französischen Revolution, kannst du sie zusammenfassen?", Notizabsicht.INHALT),
    ("Erstelle eine Zusammenfassung meiner Notiz zur Industrialisierung", Notizabsicht.INHALT),
    ("Gibt es eine Notiz von mir zu Mathe?", Notizabsicht.TITEL),
    ("Gibt es in meinen Notizen etwas zu Mathe?", Notizabsicht.TITEL),
    ("Zeig mir meine Notizen zu Geschichte", Notizabsicht.TITEL),
    # F24/K1 (22.11.): Ein Schrägstrich ist kein Dateipfad – vorher wurden diese Fragen nicht erkannt.
    ("Was steht in meiner Notiz zu Bio/Chemie?", Notizabsicht.INHALT),
    ("Fasse meine Notiz zum 1./2. Weltkrieg zusammen", Notizabsicht.INHALT),
    ("Welche Notizen habe ich zu Mathe/Physik?", Notizabsicht.TITEL),
    # F24/K2 (22.11.): „ToDo“ bzw. „nicht“ im Satz – vorher Notizaufgabe ohne Notizwerkzeuge (→ „blocked“).
    ("Welche Notizen habe ich zu TODO-Kommentaren?", Notizabsicht.TITEL),
    ("Ich weiß nicht, was in meiner Notiz zur Industrialisierung steht", Notizabsicht.INHALT),
]


@pytest.mark.parametrize("frage, absicht", NOTIZFRAGEN)
def test_notizabsicht_unterscheidet_inhalt_und_titel(frage, absicht):
    assert notizabsicht(frage) is absicht


@pytest.mark.parametrize("frage", [frage for frage, _ in NOTIZFRAGEN] + [
    "Was steht in meiner Notiz zur Industrialisierung?", "Welche Notizen habe ich zu Mathe?",
    "Fasse meine Notiz Industrialisierung zusammen", "Suche meine Mitschrift zur Industrialisierung.",
])
def test_erkannte_notizfragen_bekommen_immer_die_notizwerkzeuge(frage):
    """F24/K2: Klassifikation und Routing treffen dieselbe Entscheidung – erkannte Notizfrage ⇒ Notizaufgabe UND
    nur lesende Notizwerkzeuge, auch wenn im Satz „ToDo“ oder „nicht“ vorkommt."""
    assert klassifiziere(frage).typ in {Aufgabentyp.DATEI_ANALYSE, Aufgabentyp.DATEISUCHE}
    assert {s["function"]["name"] for s in DLiveInternalTools().tool_schemas_for_request(frage)} == {"search_notes", "read_note"}


@pytest.mark.parametrize("frage", [
    "Erkläre mir die soziale Frage während der Industrialisierung.",
    "Wie schreibe ich gute Notizen?",
    "Was ist eine gute Notiz-App?",
    "Erstelle eine Notiz: Einkaufsliste",                       # neue Notiz anlegen – kein Lesen
    "Speichere das als Notiz",
    "Ich habe eine Notiz zu Mathe gemacht, erkläre mir die p-q-Formel.",   # Erklärauftrag, kein Notizinhalt
    "Lies nicht meine Notizen, sondern erkläre mir Photosynthese",          # verneint
    "Erstelle aus meiner Notiz zur Hausaufgabe ein ToDo",                   # andere Aktion: nicht Teil von Stufe 1
    "Was steht in meiner Notiz-Datei notes.md?",                            # Projektdatei, keine DLive-Notiz
    "moin jarvis ich bin max",
])
def test_ohne_eigenen_notizbezug_bleibt_alles_beim_alten(frage):
    assert notizabsicht(frage) is None
    assert klassifiziere(frage).notizabsicht is None


def test_notiz_anlegen_bekommt_weiter_das_anlegewerkzeug():
    schemas = DLiveInternalTools().tool_schemas_for_request("Erstelle eine Notiz: Einkaufsliste")
    assert [s["function"]["name"] for s in schemas] == ["create_note"]


# ================================================================== LOGIK: Quellenbuch
def test_quellenbuch_zaehlt_nur_lesen_mit_notiztext_als_beleg():
    buch = Quellenbuch()
    buch.erfasse("create_todo", {"titel": "x"}, {"success": True, "status": "success", "result": "ok"})   # ignoriert
    buch.erfasse("search_notes", {"query": "Industrialisierung"}, GEFUNDEN)
    buch.erfasse("tool_read_note", {"note_id": "Mitschrift Industrialisierung"}, ID_UNBEKANNT)
    buch.erfasse("read_note", {"note_id": "leer"}, {"success": True, "status": "success", "result": None})
    assert buch.suche_erfolgreich and buch.lesen_versucht and not buch.gelesen
    buch.erfasse("read_note", {"note_id": "n-1"}, GELESEN)
    assert [v.note_id for v in buch.gelesen] == ["n-1"]
    assert buch.gelesen[0].zeichen == len(NOTIZTEXT)
    assert buch.gelesen[0].pruefsumme == hashlib.sha256(NOTIZTEXT.encode("utf-8")).hexdigest()[:16]
    assert buch.zeilen() == [
        "Notizsuche „Industrialisierung“: gefunden – Mitschrift Industrialisierung",
        "Notiz „Mitschrift Industrialisierung“ lesen: fehlgeschlagen (keine Notiz mit dieser ID)",
        "Notiz „leer“ lesen: fehlgeschlagen (das Werkzeug meldete Erfolg, lieferte aber keinen Notiztext)",
        f"Notiz „n-1“ gelesen ({len(NOTIZTEXT)} Zeichen)",
    ]
    beleg = buch.beleg(Notizabsicht.INHALT)
    assert beleg["art"] == BELEG_GELESEN and beleg["quellenlage"] == "gelesen" and beleg["inhaltlich_geprueft"] is False
    assert "wurde nicht geprüft" in beleg["text"] and "stützt sich" not in beleg["text"]          # F24/B2
    assert NOTIZTEXT not in str(beleg)                       # der Notiztext selbst wird nicht ins Ergebnis kopiert


@pytest.mark.parametrize("absicht, vorgaenge, lage, art, kopf", [
    (Notizabsicht.INHALT, [], "nicht_gesucht", BELEG_NICHT_GELESEN, "keine Notiz gesucht oder gelesen"),
    (Notizabsicht.INHALT, [("search_notes", SUCHE_FEHLER)], "suche_gescheitert", BELEG_NICHT_GELESEN, "Notizsuche gescheitert"),
    (Notizabsicht.INHALT, [("search_notes", NICHTS_GEFUNDEN)], "nicht_gefunden", BELEG_NICHT_GELESEN,
     "keine passende Notiz gefunden"),
    (Notizabsicht.INHALT, [("search_notes", GEFUNDEN)], "gefunden", BELEG_NICHT_GELESEN, "Notiz gefunden, aber nicht gelesen"),
    (Notizabsicht.INHALT, [("search_notes", GEFUNDEN), ("read_note", ID_UNBEKANNT)], "lesen_gescheitert",
     BELEG_NICHT_GELESEN, "Lesen der Notiz gescheitert"),
    (Notizabsicht.INHALT, [("search_notes", NICHTS_GEFUNDEN), ("read_note", ID_UNBEKANNT)], "nicht_gefunden",
     BELEG_NICHT_GELESEN, "keine passende Notiz gefunden"),                    # Leseversuch nach leerer Suche = geraten
    (Notizabsicht.INHALT, [("search_notes", GEFUNDEN), ("read_note", GELESEN)], "gelesen", BELEG_GELESEN,
     "Notiz gelesen – Antwort nach dem Lesen erstellt"),
    (Notizabsicht.TITEL, [("search_notes", GEFUNDEN)], "gefunden", BELEG_NUR_TITEL, "nur Titel aus der Notizsuche"),
    (Notizabsicht.TITEL, [("search_notes", NICHTS_GEFUNDEN)], "nicht_gefunden", BELEG_NUR_TITEL,
     "keine passende Notiz gefunden"),                                         # F24/B3: vorher „nur Titel“ ohne Titel
    (Notizabsicht.TITEL, [("search_notes", GEFUNDEN), ("read_note", ID_UNBEKANNT)], "lesen_gescheitert", BELEG_NUR_TITEL,
     "nur Titel aus der Notizsuche"),
])
def test_quellenlage_und_kopfzeile_sagen_nur_was_nachgewiesen_ist(absicht, vorgaenge, lage, art, kopf):
    """F24/B1–B3 (22.11.): Die Quellenlage unterscheidet nicht gesucht / gescheitert / nicht gefunden / gefunden /
    Lesen gescheitert / gelesen; „inhaltlich geprüft“ ist in Stufe 1 immer False; keine überhöhte Formulierung."""
    buch = Quellenbuch()
    for werkzeug, ergebnis in vorgaenge:
        buch.erfasse(werkzeug, {"query": "x"} if werkzeug == "search_notes" else {"note_id": "n-1"}, ergebnis)
    beleg = buch.beleg(absicht)
    assert (beleg["quellenlage"], beleg["art"]) == (lage, art)
    assert beleg["text"].startswith(kopf) and beleg["inhaltlich_geprueft"] is False
    assert not any(wort in beleg["text"].casefold() for wort in ("verifiziert", "verified", "vollständig belegt", "stützt sich"))


@pytest.mark.parametrize("ergebnis, treffer", [
    ("Found notes: Mathe Formeln", True), ("No matching notes found.", False), ("Keine passenden Notizen.", False),
    ("", False), (None, False), ([{"id": "n-1"}], True), ([], False), ("irgendein anderes Format", None),
])
def test_suchtreffer_versteht_das_format_der_notizsuche(ergebnis, treffer):
    assert suchtreffer(ergebnis) is treffer


def test_systemprompt_ergaenzt_den_hinweis_fuer_notizfragen():
    inhalt = build_system_prompt("Basis", [], aufgabe=klassifiziere(INHALT_FRAGE))
    titel = build_system_prompt("Basis", [], aufgabe=klassifiziere(TITEL_FRAGE))
    wissen = build_system_prompt("Basis", [], aufgabe=klassifiziere("Wann begann der Erste Weltkrieg?"))
    assert "erfolgreichen read_note-Ergebnis" in inhalt and "statt Inhalte zu vermuten" in inhalt
    assert "ohne read_note nicht" in titel
    assert "read_note" not in wissen


# ================================================================== MOCK: Inhaltsfragen
def test_mock_inhaltsfrage_nur_suche_ohne_lesen_eine_korrektur_dann_failed_ohne_erfundenen_inhalt():
    """Muster qwen2.5:7b (21.11.): sucht, liest nicht, erfindet Inhalt → vorher completed."""
    runtime = Skript(_antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"})]), _antwort(ERFUNDEN))
    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, lambda name, a: GEFUNDEN))
    assert abschluss["status"] == "failed"
    assert abschluss["errors"][0]["type"] == "QUELLE_NICHT_GELESEN"
    assert "Seite 56" not in abschluss["answer"] and "Kapitel 2" not in abschluss["answer"]
    assert abschluss["answer"].startswith("Ich habe keine Notiz gelesen; die Aufgabe ist deshalb nicht als erledigt gewertet.")
    assert "- Notizsuche „Industrialisierung“: gefunden – Mitschrift Industrialisierung" in abschluss["answer"]
    assert runtime.korrekturen() == 1 and len(runtime.anfragen) == 3        # Suche, Antwort, genau EINE Korrektur
    assert abschluss["beleg"]["art"] == BELEG_NICHT_GELESEN
    assert abschluss["beleg"]["quellen"] == ["Notizsuche „Industrialisierung“: gefunden – Mitschrift Industrialisierung"]


def test_mock_inhaltsfrage_ganz_ohne_werkzeug_eine_korrektur_dann_failed():
    """Muster vom 21.11. vor der Reparatur: Antwort aus dem Gedächtnis, kein Werkzeug."""
    runtime = Skript(_antwort(ERFUNDEN))
    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, lambda name, a: GEFUNDEN, aufgerufen := []))
    assert aufgerufen == [] and len(runtime.anfragen) == 2 and runtime.korrekturen() == 1
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "QUELLE_NICHT_GELESEN"
    assert ERFUNDEN not in abschluss["answer"]
    assert "- Es wurde keine Notiz gesucht oder gelesen." in abschluss["answer"]


def test_mock_fehlgeschlagenes_lesen_endet_ohne_weitere_korrekturrunde_ehrlich_failed():
    """Muster J11 (live 18.11./21.11.): Suche liefert nur den Titel, das Modell übergibt ihn als ID → NOT_FOUND."""
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": "Mitschrift Industrialisierung"}, 2)]),
        _antwort(ERFUNDEN),
    )

    def ergebnisse(name, argumente):
        return GEFUNDEN if name == "search_notes" else ID_UNBEKANNT

    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, ergebnisse))
    assert abschluss["status"] == "failed"
    assert [f["type"] for f in abschluss["errors"]] == ["QUELLE_NICHT_GELESEN", "NOT_FOUND"]
    assert len(runtime.anfragen) == 3 and runtime.korrekturen() == 0          # Lesen wurde versucht: keine Korrektur
    assert abschluss["answer"].startswith("Ich konnte den Inhalt deiner Notiz nicht lesen;")
    assert "- Notiz „Mitschrift Industrialisierung“ lesen: fehlgeschlagen (keine Notiz mit dieser ID)" in abschluss["answer"]
    assert ERFUNDEN not in abschluss["answer"]


def test_mock_wiederholt_fehlschlagendes_lesen_endet_mit_verstaendlicher_notizantwort():
    """Muster llama3.2 (Nachmessung 21.11.): read_note mit dem Titel als ID, identisch wiederholt → Wiederholungsstopp.
    Vorher stand dann die technische Stoppmeldung da; jetzt derselbe feste Text wie bei jedem nicht gelesenen Inhalt."""
    lesen = _aufruf("read_note", {"note_id": "Mitschrift Industrialisierung"}, 2)
    runtime = Skript(_antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"}, 1)]),
                     _antwort(calls=[lesen]), _antwort(calls=[lesen]), _antwort(calls=[lesen]))

    def ergebnisse(name, argumente):
        return GEFUNDEN if name == "search_notes" else ID_UNBEKANNT

    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, ergebnisse, aufgerufen := []))
    assert [name for name, _ in aufgerufen] == ["search_notes", "read_note"]   # die Wiederholung wird nicht ausgeführt
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "QUELLE_NICHT_GELESEN"
    assert abschluss["answer"].startswith("Ich konnte den Inhalt deiner Notiz nicht lesen;")
    assert "Wiederholter identischer Werkzeugaufruf" not in abschluss["answer"]


def test_mock_schraegstrich_frage_ist_jetzt_quellengebunden():
    """F24/K1 (22.11.): „Bio/Chemie“ lief vorher als Coding-Frage ohne Quellenbindung (erfundener Inhalt möglich)."""
    frage = "Was steht in meiner Notiz zu Bio/Chemie?"
    runtime = Skript(_antwort(calls=[_aufruf("search_notes", {"query": "Bio/Chemie"})]),
                     _antwort("Deine Notiz enthält die Zellatmung und das Periodensystem."))
    gefunden = {"success": True, "status": "success", "result": "Found notes: Bio/Chemie Wiederholung"}
    abschluss = _chat(frage, runtime, _executor(frage, lambda name, a: gefunden))
    assert abschluss["aufgabe"]["typ"] == "datei_analyse" and abschluss["aufgabe"]["notizabsicht"] == "inhalt"
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "QUELLE_NICHT_GELESEN"
    assert "Zellatmung" not in abschluss["answer"] and abschluss["beleg"]["quellenlage"] == "gefunden"


def test_mock_inhaltsfrage_ohne_treffer_meldet_quelle_nicht_gefunden():
    runtime = Skript(_antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"})]),
                     _antwort("Leider keine Notiz gefunden."))
    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, lambda name, a: NICHTS_GEFUNDEN))
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "QUELLE_NICHT_GEFUNDEN"
    assert abschluss["answer"].startswith("Ich habe keine passende Notiz gefunden;")


def test_mock_positiver_fall_erfolgreich_gelesene_notiz_ergibt_completed_mit_quelle():
    """MOCK-TEST (ausdrücklich): Die Notizsuche liefert hier eine ID, read_note den Notiztext – beides SIMULIERT.
    Im echten Betrieb liefert die Suche bis zur Reparatur von J11 keine IDs; dort scheitert das Lesen."""
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": "n-1"}, 2)]),
        _antwort("In deiner Mitschrift steht: Weberaufstand 1844; Hausaufgabe: Quelle M4 auf Seite 87 auswerten."),
    )

    def ergebnisse(name, argumente):
        if name == "search_notes":
            return {"success": True, "status": "success", "result": "Found notes: id=n-1 title=Mitschrift Industrialisierung"}
        return GELESEN if argumente.get("note_id") == "n-1" else ID_UNBEKANNT

    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, ergebnisse))
    assert abschluss["status"] == "completed" and abschluss["errors"] == []
    assert abschluss["answer"].startswith("In deiner Mitschrift steht: Weberaufstand 1844")
    assert abschluss["answer"].endswith(
        "Quelle: Notiz „n-1“ gelesen. Die Antwort wurde nicht automatisch mit dem Notiztext abgeglichen.")
    assert abschluss["beleg"]["art"] == BELEG_GELESEN
    assert abschluss["beleg"]["gelesene_notizen"] == [
        {"note_id": "n-1", "titel": "", "zeichen": len(NOTIZTEXT),      # titel: seit E20 (B5); MOCK-Format ohne Trefferzeilen
         "pruefsumme": hashlib.sha256(NOTIZTEXT.encode("utf-8")).hexdigest()[:16]}]
    assert runtime.korrekturen() == 0
    assert "verified" not in str(abschluss)                  # keine irreführende Bezeichnung (Vorgabe des Nutzers)


def test_mock_korrekturrunde_kann_zum_lesen_fuehren():
    """MOCK: Erst Antwort aus dem Gedächtnis → die eine Korrekturrunde → Modell sucht und liest (simuliert)."""
    runtime = Skript(
        _antwort(ERFUNDEN),
        _antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": "n-1"}, 2)]),
        _antwort("Hausaufgabe: Quelle M4 auf Seite 87 auswerten."),
    )

    def ergebnisse(name, argumente):
        return {"success": True, "status": "success", "result": "Found notes: n-1"} if name == "search_notes" else GELESEN

    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, ergebnisse))
    assert abschluss["status"] == "completed" and runtime.korrekturen() == 1
    assert ERFUNDEN not in abschluss["answer"] and abschluss["beleg"]["art"] == BELEG_GELESEN


def test_mock_hoechstens_eine_korrekturrunde_auch_wenn_das_modell_weiter_nur_sucht():
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"}, 1)]),
        _antwort(ERFUNDEN),
        _antwort(calls=[_aufruf("search_notes", {"query": "Mitschrift"}, 2)]),
        _antwort(ERFUNDEN),
    )
    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, lambda name, a: GEFUNDEN))
    assert runtime.korrekturen() == 1 and len(runtime.anfragen) == 4
    assert runtime.korrekturen(ABLEHNUNG_BEI_AKTION) == 0
    assert abschluss["status"] == "failed" and ERFUNDEN not in abschluss["answer"]


@pytest.mark.parametrize("leseergebnis, beschreibung", [
    (None, "Executor liefert gar kein Ergebnis"),
    ({"success": True, "status": "success", "result": None}, "Erfolg ohne Notiztext"),
    ({"success": True, "status": "failed", "result": NOTIZTEXT}, "widersprüchlicher Status"),
    ({"success": "true", "status": "success", "result": NOTIZTEXT}, "success nur als Text"),
    ({"status": "success", "result": NOTIZTEXT}, "success fehlt"),
    (RuntimeError("Datenbank gesperrt"), "Executor wirft eine Ausnahme"),
])
def test_mock_falsche_oder_fehlende_leseergebnisse_belegen_keinen_inhalt(leseergebnis, beschreibung):
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": "n-1"}, 2)]),
        _antwort("Deine Notiz handelt vom Weberaufstand 1844."),
    )

    def ergebnisse(name, argumente):
        if name == "search_notes":
            return GEFUNDEN
        if isinstance(leseergebnis, Exception):
            raise leseergebnis
        return leseergebnis

    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, ergebnisse))
    assert abschluss["status"] == "failed", beschreibung
    assert abschluss["errors"][0]["type"] == "QUELLE_NICHT_GELESEN", beschreibung
    assert "Weberaufstand" not in abschluss["answer"], beschreibung
    assert abschluss["beleg"]["art"] == BELEG_NICHT_GELESEN and abschluss["beleg"]["gelesene_notizen"] == []


# ================================================================== MOCK: Titelfragen
def test_mock_titelfrage_erfolgreiche_suche_ohne_lesen_ist_completed_mit_tatsaechlichem_suchergebnis():
    """Muster live 21.11. („Suche meine Mitschrift …“: beide Modelle erfanden danach den Inhalt)."""
    runtime = Skript(_antwort(calls=[_aufruf("search_notes", {"query": "Mathe"})]),
                     _antwort("Du hast „Mathe Formeln“ – darin stehen die p-q-Formel und der Satz des Pythagoras."))
    ergebnis = {"success": True, "status": "success", "result": "Found notes: Mathe Formeln"}
    abschluss = _chat(TITEL_FRAGE, runtime, _executor(TITEL_FRAGE, lambda name, a: ergebnis))
    assert abschluss["status"] == "completed" and abschluss["errors"] == []
    assert abschluss["answer"] == ("Ergebnis der Notizsuche (nur Titel – Inhalte habe ich nicht gelesen):\n"
                                   "- Notizsuche „Mathe“: gefunden – Mathe Formeln")
    assert "Pythagoras" not in abschluss["answer"]
    assert len(runtime.anfragen) == 2 and runtime.korrekturen(ABLEHNUNG_BEI_AKTION) == 0
    assert abschluss["beleg"]["art"] == BELEG_NUR_TITEL


def test_mock_titelfrage_ohne_treffer_ist_completed():
    runtime = Skript(_antwort(calls=[_aufruf("search_notes", {"query": "Mathe"})]), _antwort("Nichts gefunden."))
    abschluss = _chat(TITEL_FRAGE, runtime, _executor(TITEL_FRAGE, lambda name, a: NICHTS_GEFUNDEN))
    assert abschluss["status"] == "completed"
    assert "- Notizsuche „Mathe“: keine passende Notiz gefunden" in abschluss["answer"]


def test_mock_titelfrage_ohne_werkzeug_eine_korrektur_dann_failed_ohne_modelltext():
    """Muster qwen2.5:7b (21.11.): „schaue ich mal nach … Hast du bestimmte Themen im Auge?“ – ohne Werkzeug."""
    rueckfrage = "Um dir helfen zu können, schaue ich mal nach. Hast du bestimmte Themen im Auge?"
    runtime = Skript(_antwort(rueckfrage))
    abschluss = _chat(TITEL_FRAGE, runtime, _executor(TITEL_FRAGE, lambda name, a: NICHTS_GEFUNDEN))
    assert len(runtime.anfragen) == 2 and runtime.korrekturen(ABLEHNUNG_BEI_AKTION) == 1
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "TASK_NOT_FULFILLED"
    assert rueckfrage not in abschluss["answer"]
    assert abschluss["answer"].startswith("Ich habe deine Notizen nicht durchsucht;")


def test_mock_titelfrage_mit_gescheiterter_suche_ist_failed():
    runtime = Skript(_antwort(calls=[_aufruf("search_notes", {"suchbegriff": "Mathe"})]),
                     _antwort("Du hast die Notiz Mathe Formeln."))
    fehler = {"success": False, "status": "failed", "result": None,
              "error": {"type": "INVALID_ARGUMENT", "message": "Parameter 'query' fehlt", "recoverable": True}}
    abschluss = _chat(TITEL_FRAGE, runtime, _executor(TITEL_FRAGE, lambda name, a: fehler))
    assert abschluss["status"] == "failed" and "Mathe Formeln" not in abschluss["answer"]
    assert abschluss["answer"].startswith("Die Notizsuche ist nicht gelungen;")
    assert "- Notizsuche (ohne Suchbegriff): fehlgeschlagen (Parameter 'query' fehlt)" in abschluss["answer"]


# ================================================================== MOCK: Statusvergabe in Sonderfällen
def test_mock_verweigertes_lesen_bleibt_blocked():
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": "n-1"}, 2)]),
        _antwort(ERFUNDEN),
    )
    verweigert = {"success": False, "status": "failed", "result": None,
                  "error": {"type": "PERMISSION_DENIED", "message": "Werkzeug gesperrt", "recoverable": False}}
    abschluss = _chat(INHALT_FRAGE, runtime, _executor(INHALT_FRAGE, lambda name, a: GEFUNDEN if name == "search_notes" else verweigert))
    assert abschluss["status"] == "blocked" and ERFUNDEN not in abschluss["answer"]
    assert abschluss["beleg"]["art"] == BELEG_NICHT_GELESEN


@pytest.mark.parametrize("frage", [INHALT_FRAGE, TITEL_FRAGE])
def test_mock_ohne_freigegebenes_notizwerkzeug_blocked_ohne_modellaufruf(frage):
    """Z. B. wenn der Nutzer search_notes/read_note gesperrt hat: kein Modelltext über Notizen (vorher erschien er)."""
    runtime = Skript(_antwort(ERFUNDEN))
    executor = _executor(frage, lambda name, a: GEFUNDEN)
    executor.tool_schemas = []
    abschluss = _chat(frage, runtime, executor)
    assert runtime.anfragen == []
    assert abschluss["status"] == "blocked" and abschluss["errors"][0]["type"] == "TOOL_NOT_AVAILABLE"
    assert abschluss["answer"].startswith("Ich kann deine Notizen hier nicht lesen")
    assert abschluss["beleg"]["art"] == BELEG_NICHT_GELESEN


def test_mock_andere_aufgaben_bekommen_kein_belegfeld():
    runtime = Skript(_antwort("Der Erste Weltkrieg begann 1914."))
    frage = "Wann begann der Erste Weltkrieg?"
    abschluss = _chat(frage, runtime, _executor(frage, lambda name, a: {}))
    assert abschluss["status"] == "completed" and "beleg" not in abschluss


def test_mock_coding_modus_meldet_notizfragen_ehrlich_als_blocked(tmp_path):
    """Der Coding-Modus sieht nur Projektdateien – keine Projektanalyse, die Notizinhalte vermuten könnte."""
    class Client:
        def __init__(self):
            self.aufrufe = 0

        def chat(self, *args, **kwargs):
            self.aufrufe += 1
            return {"message": {"content": ERFUNDEN}, "done_reason": "stop"}

    client = Client()
    workspace = RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")
    ergebnis = CodingOrchestrator(client, router=None).run(INHALT_FRAGE, workspace, effort=EffortLevel.NORMAL)
    assert ergebnis.status == "blocked" and client.aufrufe == 0
    assert "keinen Zugriff auf deine DLive-Notizen" in ergebnis.answer and ERFUNDEN not in ergebnis.answer


@pytest.mark.parametrize("frage", ["Zeig mir meine Notizen zum Projekt", "Welche Notizen habe ich zu TODO-Kommentaren im Code?"])
def test_mock_coding_modus_laesst_notizfragen_mit_projektbezug_als_projektanalyse_zu(tmp_path, frage):
    """F24/K3 (22.11.): Mit ausdrücklichem Projektbezug meint die Frage im Coding-Modus Projektdateien – keine
    Blockade, sondern die nur lesende Projektanalyse (MOCK: Attrappen-Client und -Router)."""
    class Client:
        def __init__(self):
            self.aufrufe = 0

        def chat(self, *args, **kwargs):
            self.aufrufe += 1
            return {"message": {"content": "Im Projekt habe ich keine Notizdateien gefunden; app.py enthält nur VALUE = 1."},
                    "done_reason": "stop"}

    class Router:
        def route(self, role, effort, **kwargs):
            return SimpleNamespace(model="fake", role=role)

        def reviewer_models(self, effort, *, implementation_model):
            return ()

    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    client = Client()
    workspace = RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")
    ergebnis = CodingOrchestrator(client, Router()).run(frage, workspace, effort=EffortLevel.NORMAL)
    assert client.aufrufe >= 1 and "keinen Zugriff auf deine DLive-Notizen" not in ergebnis.answer
    assert ergebnis.changed_paths == ()                     # nur lesend


# ================================================================== ECHTE WERKZEUGE (Wegwerf-DB), Modell = Attrappe
# Bis E20 stand hier „heute J11: Lesen scheitert“ (die Suche nannte nur Titel). Seit E20 P1 nennt die Suche die ID;
# der Test ist deshalb bewusst ersetzt durch den positiven Pfad, die Titel-Auflösung und die geratene ID.
TREU = "In deiner Mitschrift steht: Weberaufstand 1844 in Schlesien; Hausaufgabe: Quelle M4 auf Seite 87 auswerten."
TESTTITEL = "F21 Testmitschrift Industrialisierung"


@pytest.fixture
def leere_db(tmp_path, monkeypatch):
    """Eigene, leere Wegwerf-Datenbank für einen Test (Muster aus test_notizen) – Treffer anderer Tests stören nicht."""
    import config.settings as settings
    from src.infrastructure.database.repository import DatabaseManager

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    yield tmp_path
    DatabaseManager.reset()


def _echter_executor(frage):
    werkzeuge = DLiveInternalTools()

    def executor(name, argumente):
        return werkzeuge.execute_result(name, argumente, user_request=frage)
    executor.tool_schemas = werkzeuge.tool_schemas_for_request(frage)
    executor.direct_intent = None
    return executor


def test_echte_notizwerkzeuge_suche_nennt_id_lesen_gelingt_quelle_nennt_titel(leere_db):
    """Echte DLiveInternalTools + echte Notizdatenbank (Wegwerf-Ordner aus conftest), nur das Modell ist eine Attrappe."""
    note_id = NoteService().add_note(NoteDTO(titel=TESTTITEL, inhalt=NOTIZTEXT, ordner="Schule"))
    frage = "Was steht in meiner Notiz F21 Testmitschrift?"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "F21 Testmitschrift"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": note_id}, 2)]),
        _antwort(TREU),
    )
    abschluss = _chat(frage, runtime, _echter_executor(frage))
    assert abschluss["status"] == "completed" and abschluss["errors"] == []
    assert abschluss["answer"] == (f"{TREU}\n\nQuelle: Notiz „{TESTTITEL}“ gelesen. Die Antwort wurde nicht automatisch "
                                   "mit dem Notiztext abgeglichen.")
    beleg = abschluss["beleg"]
    assert beleg["art"] == BELEG_GELESEN and beleg["inhaltlich_geprueft"] is False
    assert beleg["gelesene_notizen"] == [{"note_id": note_id, "titel": TESTTITEL, "zeichen": len(NOTIZTEXT),
                                          "pruefsumme": hashlib.sha256(NOTIZTEXT.encode("utf-8")).hexdigest()[:16]}]
    assert beleg["quellen"] == [f"Notizsuche „F21 Testmitschrift“: gefunden – {TESTTITEL}",
                                f"Notiz „{TESTTITEL}“ gelesen ({len(NOTIZTEXT)} Zeichen)"]


def test_echte_notizwerkzeuge_titel_statt_id_nur_bei_eindeutigem_titel(leere_db):
    service = NoteService()
    service.add_note(NoteDTO(titel="Formelsammlung", inhalt="a² + b² = c²"))
    erste = service.add_note(NoteDTO(titel="Doppelt", inhalt="eins"))
    zweite = service.add_note(NoteDTO(titel="doppelt ", inhalt="zwei"))
    werkzeuge = DLiveInternalTools()
    assert werkzeuge.execute_result("read_note", {"note_id": "Formelsammlung"})["result"] == "a² + b² = c²"
    assert werkzeuge.execute_result("read_note", {"note_id": "„Formelsammlung“"})["result"] == "a² + b² = c²"
    mehrdeutig = werkzeuge.execute_result("read_note", {"note_id": "Doppelt"})
    assert mehrdeutig["success"] is False and mehrdeutig["error"]["type"] == "NOT_FOUND"
    assert erste in mehrdeutig["error"]["message"] and zweite in mehrdeutig["error"]["message"]


def test_echte_notizwerkzeuge_geratene_id_scheitert_und_jarvis_meldet_das_ehrlich(leere_db):
    NoteService().add_note(NoteDTO(titel=TESTTITEL, inhalt=NOTIZTEXT, ordner="Schule"))
    frage = "Was steht in meiner Notiz F21 Testmitschrift?"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "F21 Testmitschrift"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": "n-999"}, 2)]),
        _antwort(ERFUNDEN),
    )
    abschluss = _chat(frage, runtime, _echter_executor(frage))
    assert abschluss["status"] == "failed" and ERFUNDEN not in abschluss["answer"]
    assert f"- Notizsuche „F21 Testmitschrift“: gefunden – {TESTTITEL}" in abschluss["answer"]
    assert "- Notiz „n-999“ lesen: fehlgeschlagen (keine Notiz mit dieser ID)" in abschluss["answer"]
    assert [f["type"] for f in abschluss["errors"]] == ["QUELLE_NICHT_GELESEN", "NOT_FOUND"]
