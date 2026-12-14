"""Jarvis Agent Core – Tests zur Reparatur (Auftrag „Ultimate Fix Prompt – Jarvis Agent Core“).

Alle Tests hier sind MOCK-Tests: Das Sprachmodell wird durch Attrappen ersetzt, Werkzeuge laufen gegen
Wegwerfordner. Sie prüfen das Verhalten der Steuerung (Parser, Validierung, Klassifikation, Recovery,
Status, Kontext) – nicht die Qualität echter Modelle. Echte Läufe gegen lokales Ollama: siehe
``src/infrastructure/ai/tests/test_coding_agent_e2e.py`` (nur mit ``DLIVE_RUN_OLLAMA_E2E=1``).

Die zwölf Pflichtszenarien des Auftrags sind mit „Szenario n“ gekennzeichnet.
"""
from __future__ import annotations

import json
import queue
import threading
from types import SimpleNamespace

import pytest

from src.application.services.coding_agent_session import CodingAgentSession
from src.infrastructure.ai.agentensteuerung import (
    BLOCKIERENDE_FEHLER,
    Antwortteil,
    behauptet_persistente_aktion,
    direkt_beantworten,
    fehlende_teilaufgaben,
    fragt_um_erlaubnis_statt_zu_lesen,
    grenzen_fuer,
    ist_ablehnung,
    werkzeugergebnis_text,
)
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp, genannte_pfade, klassifiziere
from src.infrastructure.ai.coding_orchestrator import (
    CodingOrchestrator,
    _review_requests_changes,
    _task_requires_changes,
    parse_tool_calls,
)
from src.infrastructure.ai.coding_tools import CodingToolbox
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_registry import ModelRecord
from src.infrastructure.ai.model_router import AgentRole, EffortLevel, ModelProfileStore, ModelRouter
from src.infrastructure.ai.repository_workspace import RepositoryWorkspace
from src.infrastructure.ai.tool_call_parsing import analysiere_tool_calls, rueckmeldung_formatfehler
from src.infrastructure.ai.tool_results import ToolExecutionResult, ToolStatus
from src.infrastructure.ai.tool_validation import ToolArgumentError, argumente_pruefen

GESCHICHTE = (
    "Erstelle eine vollständige Lernunterlage zur sozialen Frage während der Industrialisierung. Behandle Arbeits- "
    "und Lebensbedingungen der Arbeiter, Lösungsversuche von Unternehmern und Arbeitern, Kommunismus, SPD und die "
    "Wirksamkeit der verschiedenen Lösungsansätze. Erstelle außerdem eine anspruchsvolle Klausursimulation."
)
LIVE_ABLEHNUNG = (
    "Entschuldigung, aber ich kann derzeit keine vollständige Lernunterlage oder Klausursimulation erstellen. "
    "Derzeit habe ich keine freigegebenen Werkzeuge für diese Aufgabe."
)


# ------------------------------------------------------------------ Hilfen
@pytest.fixture
def toolbox(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\nKleiner und Frauenarbeit\n", encoding="utf-8")
    return CodingToolbox(RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state"))


def _sitzung(runtime):
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.runtime = runtime
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}
    session.pending_direct_action = None
    return session


def _chat(question, runtime, executor, history=None):
    session = _sitzung(runtime)
    session._run_chat(question, EffortLevel.NORMAL, "fake", history or [], executor, threading.Event())
    nachrichten = []
    while not session.messages.empty():
        nachrichten.append(session.messages.get_nowait())
    return next(n.payload for n in nachrichten if n.kind == "chat_completed"), nachrichten


def _antwort(text="", calls=(), abbruch=None):
    calls = list(calls)
    nachricht = {"role": "assistant", "content": text, "tool_calls": calls} if calls else None
    return SimpleNamespace(text=text, model="fake", tool_calls=tuple(calls), assistant_message=nachricht, abbruchgrund=abbruch)


def _aufruf(name, argumente, nummer=1):
    return {"id": f"call-{nummer}", "type": "function", "function": {"name": name, "arguments": argumente}}


class Skript:
    """Attrappen-Modell: liefert vorbereitete Antworten der Reihe nach und merkt sich jede Anfrage."""

    def __init__(self, *antworten):
        self.antworten = list(antworten)
        self.anfragen = []

    def answer(self, question, **kwargs):
        self.anfragen.append({"question": question, **kwargs})
        return self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]


def _executor(ergebnisse, schemas, aufgerufen):
    def executor(name, argumente):
        aufgerufen.append((name, dict(argumente)))
        ergebnis = ergebnisse(name, argumente)
        return {"tool": name, "arguments": argumente, **ergebnis}
    executor.tool_schemas = schemas
    executor.direct_intent = None
    return executor


def _schema(name, eigenschaften=None, pflicht=()):
    return {"type": "function", "function": {"name": name, "description": name, "parameters": {
        "type": "object", "properties": eigenschaften or {}, "required": list(pflicht), "additionalProperties": False}}}


# ================================================================== Szenario 1–4: Schemas, Validierung, Werkzeuge
def test_szenario_1_korrektes_schema_wird_validiert_und_parameters_bleiben_erhalten(toolbox):
    """Problem A: {"name": "search_text", "parameters": {...}} kam im Coding-Agenten ohne Argumente an."""
    text = '{"name": "search_text", "parameters": {"limit": "50", "query": "Kleiner und Frauenarbeit"}}'
    calls = parse_tool_calls({"content": text}, {"search_text"})
    assert calls == [{"name": "search_text", "arguments": {"limit": "50", "query": "Kleiner und Frauenarbeit"}}]

    ergebnis = toolbox.execute("search_text", calls[0]["arguments"])
    assert ergebnis.success is True
    assert ergebnis.arguments == {"limit": 50, "query": "Kleiner und Frauenarbeit"}   # sichere Umwandlung "50" → 50
    assert any("limit" in hinweis for hinweis in ergebnis.hinweise)


def test_szenario_2_fehlender_pflichtparameter_liefert_praezisen_fehler(toolbox):
    ergebnis = toolbox.execute("search_text", {})
    assert ergebnis.success is False and ergebnis.error.type == "INVALID_ARGUMENT"
    assert ergebnis.error.recoverable is True
    meldung = ergebnis.error.message
    assert "Parameter 'query'" in meldung and "fehlt" in meldung and "erwartet" in meldung
    assert "Gültiger Aufruf" in meldung and 'search_text({"query"' in meldung


def test_szenario_3_falscher_datentyp_wird_kontrolliert_behandelt(toolbox):
    falsch = toolbox.execute("search_text", {"query": "VALUE", "limit": "viele"})
    assert falsch.error.type == "INVALID_ARGUMENT"
    assert "Parameter 'limit'" in falsch.error.message and 'erwartet ganze Zahl, erhalten Text "viele"' in falsch.error.message
    zahl_statt_pfad = toolbox.execute("read_file", {"relative_path": 4})
    assert zahl_statt_pfad.error.type == "INVALID_ARGUMENT"            # keine stille Umwandlung Zahl → Text
    with pytest.raises(ToolArgumentError) as fehler:
        argumente_pruefen("x", {"type": "object", "properties": {"n": {"type": "integer", "maximum": 5}}}, {"n": 9})
    assert fehler.value.details()["probleme"][0]["parameter"] == "n"


def test_szenario_4_unbekanntes_werkzeug_und_unbekannter_parameter_sind_verstaendlich(toolbox):
    unbekannt = toolbox.execute("delete_everything", {})
    assert unbekannt.error.type == "TOOL_UNAVAILABLE" and unbekannt.error.recoverable is True
    assert "Available tools:" in unbekannt.error.message and "search_text" in unbekannt.error.message

    parameter = toolbox.execute("project_summary", {"limit": "100"})          # live beobachteter Modellfehler
    assert parameter.error.type == "INVALID_ARGUMENT" and parameter.error.recoverable is True
    assert "unbekannter Parameter" in parameter.error.message

    analyse = analysiere_tool_calls({"tool_calls": [_aufruf("delete_everything", {})]}, {"search_text"})
    assert analyse.calls == [] and analyse.unbekannt == ["delete_everything"]
    rueckmeldung = rueckmeldung_formatfehler(analyse, {"search_text"})
    assert "NICHT ausgeführt" in rueckmeldung and "search_text" in rueckmeldung


def test_unbekanntes_werkzeug_im_agenten_bekommt_rueckmeldung_statt_stillem_verwerfen(toolbox):
    class Client:
        def __init__(self):
            self.nachrichten = []

        def chat(self, model, messages, **kwargs):
            self.nachrichten.append(list(messages))
            if len(self.nachrichten) == 1:
                return {"message": {"tool_calls": [_aufruf("delete_everything", {})]}}
            return {"message": {"content": "Analyse ohne das Werkzeug: VALUE steht in app.py."}}

    client = Client()
    antwort, verlauf = CodingOrchestrator(client, router=None)._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.REPOSITORY_ANALYST), task="Inspect", toolbox=toolbox,
        effort=EffortLevel.NORMAL, read_only=True, cancel_event=threading.Event(), on_token=None, events=[], progress=None,
    )
    assert antwort.startswith("Analyse ohne das Werkzeug")
    assert any("NICHT ausgeführt" in str(n.get("content")) for n in client.nachrichten[1])


# ================================================================== Szenario 5–6: Aufgabenwahl
@pytest.mark.parametrize("text, typ", [
    ("Wann begann der Erste Weltkrieg?", Aufgabentyp.WISSENSFRAGE),
    ("Erkläre mir die soziale Frage während der Industrialisierung.", Aufgabentyp.ERKLAERUNG_LERNEN),
    (GESCHICHTE, Aufgabentyp.ERKLAERUNG_LERNEN),
    ("Recherchiere die aktuellen Strompreise in Deutschland", Aufgabentyp.RECHERCHE),
    ("Suche meine Mitschrift zur Industrialisierung.", Aufgabentyp.DATEISUCHE),
    ("Fasse meine Notizen zu KI zusammen", Aufgabentyp.DATEI_ANALYSE),
    ("Schreibe eine Python-Funktion, die prüft, ob eine Zahl eine Primzahl ist.", Aufgabentyp.CODING),
    ("Untersuche den Fehler in meinem Ollama-Client.", Aufgabentyp.PROJEKTANALYSE),
    ("Repariere den Bug in coding_orchestrator.py", Aufgabentyp.PROJEKTAENDERUNG),
    ("Erstelle eine Lernunterlage zu Photosynthese und speichere sie als Word-Datei", Aufgabentyp.MEHRSTUFIG),
    ("Erstelle mir ein Todo: Einkaufen", Aufgabentyp.APP_AKTION),
    ("moin jarvis ich bin max", Aufgabentyp.WISSENSFRAGE),
    ("erstelle kein todo", Aufgabentyp.WISSENSFRAGE),
])
def test_klassifikation_unterscheidet_die_neun_aufgabentypen(text, typ):
    profil = klassifiziere(text)
    assert profil.typ is typ, profil.gruende
    assert profil.gruende                                            # Entscheidung ist begründet


def test_geschichtsaufgabe_braucht_weder_dateien_noch_dateiaenderung():
    profil = klassifiziere(GESCHICHTE)
    assert profil.direkt_beantworten and not profil.darf_dateien_durchsuchen
    assert _task_requires_changes(GESCHICHTE) is False               # vorher: True („erstelle“) → blocked
    assert profil.teilaufgaben == (
        "Arbeits- und Lebensbedingungen der Arbeiter", "Lösungsversuche von Unternehmern und Arbeitern",
        "Kommunismus", "SPD", "die Wirksamkeit der verschiedenen Lösungsansätze", "anspruchsvolle Klausursimulation",
    )


class FakeRouter:
    def __init__(self):
        self.rollen = []

    def route(self, role, effort, **kwargs):
        self.rollen.append((role, kwargs.get("erfordert_werkzeuge", False)))
        return SimpleNamespace(model="fake", role=role)

    def reviewer_models(self, effort, *, implementation_model):
        return ()


def test_szenario_5_wissensfrage_im_coding_modus_ohne_dateisuche(tmp_path):
    class Client:
        def __init__(self):
            self.aufrufe = []

        def chat(self, model, messages, **kwargs):
            self.aufrufe.append(kwargs)
            return {"message": {"content": "Die soziale Frage bezeichnet … (ausführliche Erklärung)."}, "done_reason": "stop"}

    client, router = Client(), FakeRouter()
    workspace = RepositoryWorkspace(tmp_path, state_dir=tmp_path / "state")
    ergebnis = CodingOrchestrator(client, router).run(
        "Erkläre mir die soziale Frage während der Industrialisierung.", workspace, effort=EffortLevel.NORMAL,
    )
    assert ergebnis.status == "completed"
    assert ergebnis.tool_calls == () and ergebnis.changed_paths == ()
    assert all(not aufruf.get("tools") for aufruf in client.aufrufe)   # keine Werkzeuge angeboten
    assert router.rollen == [(AgentRole.GENERAL, False)]               # kein Repository-Analyst, kein Coder
    assert "Erklärung/Lernaufgabe" in ergebnis.answer


def test_szenario_5_wissensfrage_im_chat_ohne_werkzeuge():
    runtime = Skript(_antwort("Die soziale Frage bezeichnet die Not der Industriearbeiter im 19. Jahrhundert …"))
    executor = _executor(lambda *a: {}, DLiveInternalTools().tool_schemas_for_request("Erkläre mir die soziale Frage."), [])
    abschluss, _ = _chat("Erkläre mir die soziale Frage während der Industrialisierung.", runtime, executor)
    assert executor.tool_schemas == []
    assert abschluss["status"] == "completed" and abschluss["tool_calls"] == 0
    assert abschluss["aufgabe"]["typ"] == "erklaerung_lernaufgabe"


def test_szenario_6_dateisuche_bekommt_passende_suchwerkzeuge():
    schemas = DLiveInternalTools().tool_schemas_for_request("Suche meine Mitschrift zur Industrialisierung.")
    assert {s["function"]["name"] for s in schemas} == {"search_notes", "read_note"}
    zusammenfassen = DLiveInternalTools().tool_schemas_for_request("Fasse meine Notizen zu KI zusammen")
    assert {s["function"]["name"] for s in zusammenfassen} == {"search_notes", "read_note"}

    aufgerufen = []
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"})]),
        _antwort("Gefunden: „Industrialisierung – Mitschrift“ (ID n-1)."),
    )
    executor = _executor(lambda *a: {"success": True, "status": "success", "result": [{"id": "n-1"}], "error": None},
                         schemas, aufgerufen)
    abschluss, _ = _chat("Suche meine Mitschrift zur Industrialisierung.", runtime, executor)
    assert aufgerufen == [("search_notes", {"query": "Industrialisierung"})]
    assert abschluss["status"] == "completed"


# ================================================================== Szenario 7–9: Recovery, Alternativen, Grenzen
def test_szenario_7_fehlgeschlagener_aufruf_wird_korrigiert_und_aufgabe_gilt_als_erledigt():
    """Ein einzelner fehlgeschlagener Aufruf darf die Aufgabe nicht auf blocked setzen, wenn er behoben wird."""
    aufgerufen = []

    def ergebnisse(name, argumente):
        if "query" not in argumente:
            return {"success": False, "status": "failed", "result": None,
                    "error": {"type": "INVALID_ARGUMENT", "message": "Parameter 'query' fehlt", "recoverable": True}}
        return {"success": True, "status": "success", "result": ["Bio lernen"], "error": None}

    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"limit": 5})]),
        _antwort(calls=[_aufruf("search_todos", {"query": "Bio"}, 2)]),
        _antwort("Gefunden: Bio lernen."),
    )
    executor = _executor(ergebnisse, [_schema("search_todos", {"query": {"type": "string"}}, ["query"])], aufgerufen)
    abschluss, _ = _chat("Suche Todo Bio", runtime, executor)
    assert [a[1] for a in aufgerufen] == [{"limit": 5}, {"query": "Bio"}]
    assert abschluss["status"] == "completed" and abschluss["errors"] == []


def test_datei_analyse_ohne_werkzeugaufruf_gilt_nicht_als_erledigt():
    """Regel aus dem Knowledge-Center-Auftrag: keine Inhalte erfinden. Antwortet das Modell auf
    „Fasse meine Notizen zusammen“ aus dem Gedächtnis, ohne die Notizen zu lesen → Korrektur, dann failed."""
    schemas = DLiveInternalTools().tool_schemas_for_request("Fasse meine Notizen zu KI zusammen")
    runtime = Skript(_antwort("Deine Notizen behandeln neuronale Netze und Transformer."))
    abschluss, _ = _chat("Fasse meine Notizen zu KI zusammen", runtime, _executor(lambda *a: {}, schemas, aufgerufen := []))
    assert aufgerufen == [] and len(runtime.anfragen) == 2            # eine Korrekturrunde
    # F21 Stufe 1 (21.11.): genauerer Fehlertyp statt TASK_NOT_FULFILLED; der erfundene Inhalt erscheint nicht mehr.
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "QUELLE_NICHT_GELESEN"
    assert "neuronale Netze" not in abschluss["answer"]


def test_szenario_7_agent_korrigiert_ungueltige_argumente(toolbox):
    class Client:
        def __init__(self):
            self.runde = 0

        def chat(self, model, messages, **kwargs):
            self.runde += 1
            if self.runde == 1:
                return {"message": {"content": '{"name": "project_summary", "parameters": {"limit": "100"}}'}}
            if self.runde == 2:
                return {"message": {"content": '{"name": "search_text", "parameters": {"query": "VALUE"}}'}}
            return {"message": {"content": "VALUE ist in app.py Zeile 1 definiert."}}

    antwort, verlauf = CodingOrchestrator(Client(), router=None)._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.REPOSITORY_ANALYST), task="Wo steht VALUE?",
        toolbox=toolbox, effort=EffortLevel.NORMAL, read_only=True, cancel_event=threading.Event(),
        on_token=None, events=[], progress=None,
    )
    assert antwort == "VALUE ist in app.py Zeile 1 definiert."
    assert [c["status"] for c in toolbox.call_log] == ["failed", "success"]
    assert "unbekannter Parameter" in verlauf[3]["content"]           # konkrete Fehlermeldung ging ans Modell


def test_szenario_8_ohne_freigabe_antwortet_das_modell_nach_korrektur_direkt():
    runtime = Skript(_antwort(calls=[_aufruf("create_todo", {"titel": "x"})]), _antwort("Moin! Wie geht's?"))
    executor = _executor(lambda *a: {}, [], aufgerufen := [])
    abschluss, _ = _chat("moin", runtime, executor)
    assert aufgerufen == []
    assert abschluss["status"] == "completed" and abschluss["answer"] == "Moin! Wie geht's?"
    assert runtime.anfragen[1]["question"].startswith("Für diese Anfrage ist kein Werkzeug freigegeben")


def test_szenario_8_modell_ohne_werkzeugfaehigkeit_wird_transparent_blockiert():
    session = _sitzung(Skript(_antwort("nie erreicht")))
    session.registry = SimpleNamespace(models=("gemma",), get=lambda name: ModelRecord(name, ollama_capabilities=("completion",)))
    executor = _executor(lambda *a: {}, [_schema("create_todo", {"titel": {"type": "string"}}, ["titel"])], [])
    session._run_chat("Erstelle ein Todo Einkaufen", EffortLevel.NORMAL, "gemma", [], executor, threading.Event())
    abschluss = [n.payload for n in list(session.messages.queue) if n.kind == "chat_completed"][0]
    assert abschluss["status"] == "blocked" and "unterstützt laut Ollama keine Werkzeugaufrufe" in abschluss["answer"]
    assert session.runtime.anfragen == []                             # kein Modellaufruf, nichts ausgeführt


def test_szenario_9_wiederholter_identischer_fehler_ohne_endlosschleife(toolbox):
    class Client:
        def __init__(self):
            self.aufrufe = 0

        def chat(self, model, messages, **kwargs):
            self.aufrufe += 1
            return {"message": {"tool_calls": [_aufruf("read_file", {"relative_path": 4})]}}

    client = Client()
    antwort, _ = CodingOrchestrator(client, router=None)._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.CODER), task="Lies etwas", toolbox=toolbox,
        effort=EffortLevel.NORMAL, read_only=True, cancel_event=threading.Event(), on_token=None, events=[], progress=None,
    )
    assert client.aufrufe <= 4                                        # nicht bis zum Budget (24)
    assert "Wiederholter identischer Werkzeugaufruf gestoppt" in antwort


def test_ungueltige_aufrufe_mit_wechselnden_argumenten_werden_begrenzt(toolbox):
    class Client:
        def __init__(self):
            self.aufrufe = 0

        def chat(self, model, messages, **kwargs):
            self.aufrufe += 1
            return {"message": {"tool_calls": [_aufruf("read_file", {"relative_path": self.aufrufe})]}}

    client = Client()
    antwort, _ = CodingOrchestrator(client, router=None)._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.CODER), task="Lies", toolbox=toolbox,
        effort=EffortLevel.NORMAL, read_only=True, cancel_event=threading.Event(), on_token=None, events=[], progress=None,
    )
    grenzen = grenzen_fuer(EffortLevel.NORMAL)
    assert client.aufrufe == grenzen.max_validierungsfehler_gesamt + 1     # + Abschlussrunde ohne Werkzeuge
    assert "ungültige Werkzeugaufrufe" in antwort


# ================================================================== Szenario 10–12: Ziel, Fortsetzung, Status
def test_szenario_10_urspruengliche_aufgabe_bleibt_ueber_viele_runden_im_kontext():
    aufgabe = "Suche alle Todos zu Bio, Chemie, Physik, Mathe und Englisch und fasse sie zusammen"
    runden = [_antwort(calls=[_aufruf("search_todos", {"query": fach}, i)]) for i, fach in
              enumerate(("Bio", "Chemie", "Physik", "Mathe", "Englisch"), 1)]
    runtime = Skript(*runden, _antwort("Zusammenfassung: …"))
    executor = _executor(lambda *a: {"success": True, "status": "success", "result": [], "error": None},
                         [_schema("search_todos", {"query": {"type": "string"}}, ["query"])], [])
    abschluss, _ = _chat(aufgabe, runtime, executor)
    letzte = runtime.anfragen[-1]
    assert abschluss["status"] == "completed"
    assert letzte["aufgabe"] == aufgabe
    assert any(n.get("role") == "user" and n.get("content") == aufgabe for n in letzte["history"])
    assert sum(1 for n in letzte["history"] if n.get("role") == "tool") == 5

    from KI_Module.ki_manager import SYSTEM_PROMPT, _nachrichten_bauen
    verlauf = [{"role": "user", "content": "alt"}] * 10 + [{"role": "user", "content": aufgabe}]
    for i in range(6):
        verlauf += [{"role": "assistant", "content": "", "tool_calls": [_aufruf("search_todos", {"query": str(i)})]},
                    {"role": "tool", "tool_name": "search_todos", "content": json.dumps({"success": True, "result": "x" * 9000})}]
    nachrichten = _nachrichten_bauen("weiter", verlauf, SYSTEM_PROMPT, None, native=False, aufgabe=aufgabe)
    assert any(n["content"] == aufgabe for n in nachrichten)          # vorher nach 4 Runden verloren
    werkzeug = next(n for n in nachrichten if n["role"] == "tool")
    assert werkzeug["content"].startswith('{"success": true')         # Anfang (Status) bleibt erhalten


def test_szenario_11_erfolgreicher_aufruf_wird_korrekt_an_das_modell_zurueckgegeben():
    runtime = Skript(_antwort(calls=[_aufruf("search_todos", {"query": "Bio"})]), _antwort("Es gibt ein Todo: Bio lernen."))
    executor = _executor(lambda *a: {"success": True, "status": "success", "result": ["Bio lernen"], "error": None},
                         [_schema("search_todos", {"query": {"type": "string"}}, ["query"])], [])
    abschluss, _ = _chat("Suche Todo Bio", runtime, executor)
    werkzeug = [n for n in runtime.anfragen[1]["history"] if n.get("role") == "tool"][-1]
    inhalt = json.loads(werkzeug["content"])
    assert inhalt["success"] is True and inhalt["result"] == ["Bio lernen"] and werkzeug["tool_call_id"] == "call-1"
    assert runtime.anfragen[1]["question"].startswith("Setze die ursprüngliche Aufgabe")
    assert abschluss["status"] == "completed" and abschluss["answer"] == "Es gibt ein Todo: Bio lernen."


def test_szenario_12_ablehnung_einer_loesbaren_aufgabe_ist_failed_nicht_completed():
    """Live beobachtet: Ablehnung + Status completed. Jetzt: Korrekturrunde, danach ehrlich failed."""
    runtime = Skript(_antwort(LIVE_ABLEHNUNG))
    executor = _executor(lambda *a: {}, [], [])
    abschluss, _ = _chat(GESCHICHTE, runtime, executor)
    assert len(runtime.anfragen) == 2                                  # genau eine Korrekturrunde
    assert "kein Werkzeug" not in runtime.anfragen[1]["question"] or "eigenen Wissen" in runtime.anfragen[1]["question"]
    assert abschluss["status"] == "failed"
    assert abschluss["errors"][0]["type"] == "TASK_NOT_FULFILLED"


def test_szenario_12_korrekturrunde_macht_aus_ablehnung_ein_ergebnis():
    vollstaendig = (
        "# Die soziale Frage\n## Arbeits- und Lebensbedingungen\n…\n## Lösungsversuche der Unternehmer und Arbeiter\n…\n"
        "## Kommunismus\n…\n## SPD\n…\n## Wirksamkeit der Lösungsansätze\n…\n## Klausursimulation\n…\n## Selbstkontrolle\n…"
    )
    runtime = Skript(_antwort(LIVE_ABLEHNUNG), _antwort(vollstaendig))
    abschluss, _ = _chat(GESCHICHTE, runtime, _executor(lambda *a: {}, [], []))
    assert abschluss["status"] == "completed" and abschluss["answer"] == vollstaendig
    assert abschluss["selbstkontrolle"]["fehlend"] == []


def test_szenario_12_coding_lauf_ohne_aenderung_ist_failed_und_abgelehnte_freigabe_blocked(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")

    class Client:
        def __init__(self, antworten):
            self.antworten = list(antworten)

        def chat(self, model, messages, **kwargs):
            return self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]

    aufgabe = "Change only app.py: set VALUE = 2 in app.py"
    ohne = CodingOrchestrator(Client([{"message": {"content": "Ich habe nichts geändert."}}]), FakeRouter()).run(
        aufgabe, RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s1"), effort=EffortLevel.QUICK,
    )
    assert ohne.status == "failed"

    bearbeiten = {"message": {"tool_calls": [_aufruf("apply_text_edit", {"path": "app.py", "old_text": "VALUE = 1", "new_text": "VALUE = 2"})]}}
    abgelehnt = CodingOrchestrator(Client([bearbeiten, {"message": {"content": "Freigabe abgelehnt."}}]), FakeRouter()).run(
        aufgabe, RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s2"), effort=EffortLevel.QUICK,
        approval=lambda aktion, detail: False,
    )
    assert abgelehnt.status == "blocked"
    assert (tmp_path / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"


# ================================================================== Weitere Absicherungen
def test_token_limit_fuehrt_zu_fortsetzung_ohne_inhaltsverlust():
    profil = klassifiziere(GESCHICHTE)
    teile = [
        Antwortteil("## Arbeits- und Lebensbedingungen … ## Lösungsversuche der Unternehmer …", "length", "m"),
        Antwortteil("## Kommunismus … ## SPD … ## Wirksamkeit … ## Klausursimulation …", "stop", "m"),
    ]
    anfragen = []

    def senden(prompt, zusatz):
        anfragen.append(prompt)
        return teile.pop(0)

    ergebnis = direkt_beantworten(senden, GESCHICHTE, profil, grenzen_fuer(EffortLevel.NORMAL))
    assert ergebnis.status == "completed" and "Arbeits- und Lebensbedingungen" in ergebnis.text and "Klausursimulation" in ergebnis.text
    assert anfragen[1].startswith("Deine Antwort wurde wegen der Längenbegrenzung abgeschnitten")
    assert any("2 zusammenhängenden Abschnitten" in h for h in ergebnis.hinweise)


def test_fortsetzung_die_den_abschnitt_neu_beginnt_wird_nicht_verdoppelt():
    """Live 17.11. (llama3.2, num_predict 500): Nach dem Abbruch bei „* Der Kommunismus:“ begann die Fortsetzung
    den ganzen Abschnitt „VI. Wirksamkeit …“ erneut – er stand danach doppelt in der Lernunterlage."""
    abschnitt = ("**VI. Wirksamkeit der verschiedenen Lösungsansätze**\n\nDie Wirksamkeit ist ein komplexes Thema, "
                 "das von vielen Faktoren abhängt.\n* Gewerkschaften: wirksam für Löhne.\n")
    teile = [
        Antwortteil("**V. SPD**\nReformpartei.\n\n" + abschnitt + "* Der Kommunismus:", "length", "m"),
        Antwortteil(abschnitt + "* Der Kommunismus: radikale Kritik.\n\n**VII. Klausursimulation**\nAufgabe 1 …", "stop", "m"),
    ]
    frage = "Erkläre mir die soziale Frage während der Industrialisierung."   # ohne Teilaufgaben → keine Ergänzungsrunde
    ergebnis = direkt_beantworten(lambda p, z: teile.pop(0), frage, klassifiziere(frage), grenzen_fuer(EffortLevel.NORMAL))
    assert ergebnis.status == "completed" and ergebnis.runden == 2
    assert ergebnis.text.count("**VI. Wirksamkeit") == 1 and ergebnis.text.count("Gewerkschaften: wirksam") == 1
    assert ergebnis.text.startswith("**V. SPD**") and ergebnis.text.endswith("Aufgabe 1 …")
    assert "* Der Kommunismus: radikale Kritik." in ergebnis.text


def test_gleiche_ueberschrift_mit_neuem_inhalt_bleibt_erhalten():
    """Gegenprobe: Eine wiederkehrende Überschrift mit NEUEM Inhalt ist kein Neustart und wird nicht entfernt."""
    teile = [
        Antwortteil("**Erwartungshorizont:**\n- Aufgabe 1: Daten zur Sozialgesetzgebung korrekt nennen und einordnen.\n", "length", "m"),
        Antwortteil("**Erwartungshorizont:**\n- Aufgabe 2: Ursachen der sozialen Frage erklären und gewichten.", "stop", "m"),
    ]
    profil = klassifiziere("Erkläre mir die soziale Frage während der Industrialisierung.")
    ergebnis = direkt_beantworten(lambda p, z: teile.pop(0), "Erkläre mir die soziale Frage.", profil, grenzen_fuer(EffortLevel.NORMAL))
    assert "Aufgabe 1: Daten" in ergebnis.text and "Aufgabe 2: Ursachen" in ergebnis.text


def test_selbstkontrolle_ergaenzt_fehlende_teile():
    profil = klassifiziere(GESCHICHTE)
    teile = [
        Antwortteil("## Arbeitsbedingungen … ## Lösungsversuche der Unternehmer … ## Kommunismus … ## SPD … ## Wirksamkeit …", "stop", "m"),
        Antwortteil("## Klausursimulation\nAufgabe 1 …", "stop", "m"),
    ]
    anfragen = []
    ergebnis = direkt_beantworten(lambda p, z: (anfragen.append(p), teile.pop(0))[1], GESCHICHTE, profil, grenzen_fuer(EffortLevel.NORMAL))
    assert anfragen[1].startswith("Selbstkontrolle: Diese verlangten Teile fehlen") and "Klausursimulation" in anfragen[1]
    assert ergebnis.status == "completed" and "Aufgabe 1" in ergebnis.text
    assert fehlende_teilaufgaben("nur Kommunismus", profil.teilaufgaben) != []


def test_zeitlimit_stoppt_weitere_runden_und_meldet_ehrlich_unvollstaendig():
    """Laufzeitgrenze (R4, Phase 4) auch im Direktpfad: Vorher wurde sie hier nie geprüft – ein langsames
    Modell (live: gemma4:12b, ~8 Token/s) konnte Korrektur-, Fortsetzungs- und Ergänzungsrunden ohne Ende anhängen."""
    profil = klassifiziere(GESCHICHTE)
    anfragen = []

    def senden(prompt, zusatz):
        anfragen.append(prompt)
        return Antwortteil("## Arbeits- und Lebensbedingungen … ## Lösungsversuche der Unternehmer …", "length", "m")

    ergebnis = direkt_beantworten(senden, GESCHICHTE, profil, grenzen_fuer(EffortLevel.NORMAL), zeit_abgelaufen=lambda: True)
    assert len(anfragen) == 1                                          # keine Fortsetzung nach Ablauf
    assert ergebnis.status == "failed" and "Arbeits- und Lebensbedingungen" in ergebnis.text   # Text bleibt erhalten
    assert {f["type"] for f in ergebnis.fehler} >= {"OUTPUT_TRUNCATED", "TIME_LIMIT"}
    assert any("Zeitlimit" in h for h in ergebnis.hinweise)


def test_zeitlimit_ohne_noetige_weitere_runde_aendert_nichts():
    profil = klassifiziere(GESCHICHTE)
    vollstaendig = ("## Arbeitsbedingungen … ## Lösungsversuche der Unternehmer … ## Kommunismus … ## SPD … "
                    "## Wirksamkeit … ## Klausursimulation …")
    ergebnis = direkt_beantworten(lambda p, z: Antwortteil(vollstaendig, "stop", "m"), GESCHICHTE, profil,
                                  grenzen_fuer(EffortLevel.NORMAL), zeit_abgelaufen=lambda: True)
    assert ergebnis.status == "completed" and ergebnis.fehler == [] and ergebnis.runden == 1


def test_berechtigungsfehler_eines_dlive_werkzeugs_ist_nicht_behebbar_und_blockiert(monkeypatch):
    """Vorher wurde ein PermissionError als allgemeiner Ausführungsfehler gemeldet; jetzt ausdrücklich
    PERMISSION_DENIED, nicht behebbar – und damit im Chat ``blocked`` (kein Korrekturversuch des Modells)."""
    werkzeuge = DLiveInternalTools()

    def verweigert():
        raise PermissionError("Zugriff verweigert")

    monkeypatch.setattr(werkzeuge, "tool_list_learning_plans", verweigert)
    ergebnis = werkzeuge.execute_result("list_learning_plans", {})
    assert ergebnis["success"] is False
    assert ergebnis["error"]["type"] == "PERMISSION_DENIED" and ergebnis["error"]["recoverable"] is False
    assert "PERMISSION_DENIED" in BLOCKIERENDE_FEHLER


def test_chat_direktpfad_beachtet_die_zeitgrenze(monkeypatch):
    import dataclasses

    from src.application.services import coding_agent_session as sitzungsmodul

    abgelaufen = dataclasses.replace(grenzen_fuer(EffortLevel.NORMAL), chat_max_dauer_s=-1)
    monkeypatch.setattr(sitzungsmodul, "grenzen_fuer", lambda effort: abgelaufen)
    runtime = Skript(_antwort(LIVE_ABLEHNUNG))
    abschluss, _ = _chat(GESCHICHTE, runtime, _executor(lambda *a: {}, [], []))
    assert len(runtime.anfragen) == 1                                  # Korrekturrunde nach Ablauf nicht mehr gestartet
    assert abschluss["status"] == "failed"
    assert {f["type"] for f in abschluss["errors"]} == {"TASK_NOT_FULFILLED", "TIME_LIMIT"}


def test_ablehnung_und_behauptungen_werden_erkannt():
    assert ist_ablehnung(LIVE_ABLEHNUNG)
    assert not ist_ablehnung("Ich kann dir das gern erklären: Die soziale Frage …")
    assert not ist_ablehnung("x " * 1200 + "ich kann nicht")
    assert behauptet_persistente_aktion("Ich habe das ToDo gespeichert.")
    assert not behauptet_persistente_aktion("Hier ist der Lernplan, den ich für dich erstellt habe: …")
    assert not behauptet_persistente_aktion("Das ToDo wurde nicht angelegt.")


def test_werkzeugergebnisse_bleiben_gueltiges_json_mit_status_vorn():
    gross = werkzeugergebnis_text({"result": "x" * 20000, "success": True, "status": "success", "tool": "read_note"})
    daten = json.loads(gross)
    assert list(daten)[:2] == ["success", "status"] and daten["result_gekuerzt"] is True and len(gross) < 7000
    ergebnis = ToolExecutionResult(success=True, status=ToolStatus.SUCCESS, tool="read_file", arguments={}, result="y" * 30000)
    assert json.loads(ergebnis.fuer_modell())["result_gekuerzt"] is True


def test_router_beachtet_werkzeugfaehigkeit_und_gibt_wissensfragen_nicht_an_codemodelle(tmp_path):
    class Registry:
        models = (
            ModelRecord("coder:latest", size_bytes=1_000, capabilities=("coding",), ollama_capabilities=("completion", "tools"), loaded=True),
            ModelRecord("gemma:latest", size_bytes=2_000, ollama_capabilities=("completion",)),
            ModelRecord("qwen:latest", size_bytes=5_000, ollama_capabilities=("completion", "tools")),
        )

    router = ModelRouter(Registry(), ModelProfileStore(tmp_path / "p.json"))
    assert router.route(AgentRole.GENERAL, EffortLevel.NORMAL).model == "gemma:latest"
    assert router.route(AgentRole.GENERAL, EffortLevel.NORMAL, erfordert_werkzeuge=True).model == "qwen:latest"
    assert router.route(AgentRole.CODER, EffortLevel.NORMAL, erfordert_werkzeuge=True).model == "coder:latest"


def test_laufzeit_fragt_modell_ohne_werkzeugfaehigkeit_ohne_werkzeuge_an():
    from KI_Module.ki_manager import LocalAIManager

    modell = ModelRecord("gemma:latest", context_length=8192, ollama_capabilities=("completion",))
    gesendet = {}

    class Client:
        def chat(self, model, messages, **kwargs):
            gesendet.update(kwargs)
            return {"message": {"content": "ok"}, "done_reason": "length"}

    manager = object.__new__(LocalAIManager)
    manager._lock = threading.RLock()
    manager.registry = SimpleNamespace(models=(modell,), get=lambda name: modell)
    manager.router = SimpleNamespace(route=lambda role, effort, **kw: SimpleNamespace(model="gemma:latest"))
    manager.client = Client()
    antwort = manager.answer("Erstelle ein Todo", tools=[_schema("create_todo")])
    assert gesendet["tools"] is None and antwort.werkzeuge_entfernt is True
    assert antwort.abbruchgrund == "length" and gesendet["options"]["num_ctx"] == 8192


def test_review_blockiert_nur_bei_wesentlichen_befunden():
    docstring = json.dumps({"status": "changes_requested", "findings": [{"severity": "low", "path": "a.py", "description": "Docstring fehlt"}]})
    hoch = json.dumps({"status": "changes_requested", "findings": [{"severity": "high", "path": "a.py", "description": "Bug"}]})
    assert _review_requests_changes(docstring) is False                # live: blockierte einen korrekten Lauf
    assert _review_requests_changes(hoch) is True


def test_projektanalyse_laeuft_nur_lesend_ohne_coder(tmp_path):
    (tmp_path / "ollama_client.py").write_text("def chat():\n    raise ValueError('kaputt')\n", encoding="utf-8")

    class Client:
        def __init__(self):
            self.werkzeuge = []
            self.runde = 0

        def chat(self, model, messages, **kwargs):
            self.runde += 1
            self.werkzeuge.append({s["function"]["name"] for s in kwargs.get("tools") or []})
            if self.runde == 1:
                return {"message": {"tool_calls": [_aufruf("read_file", {"relative_path": "ollama_client.py"})]}}
            return {"message": {"content": "Ursache: chat() wirft in ollama_client.py Zeile 2 immer ValueError('kaputt')."}}

    client, router = Client(), FakeRouter()
    ergebnis = CodingOrchestrator(client, router).run(
        "Untersuche den Fehler in meinem Ollama-Client.", RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s"),
        effort=EffortLevel.NORMAL,
    )
    assert ergebnis.status == "completed" and ergebnis.changed_paths == ()
    assert "apply_text_edit" not in set().union(*client.werkzeuge) and "read_file" in client.werkzeuge[0]
    assert [rolle for rolle, _ in router.rollen] == [AgentRole.REPOSITORY_ANALYST]
    assert "Ursache" in ergebnis.answer


def test_genannte_pfade_und_erlaubnisfragen_werden_erkannt():
    assert genannte_pfade(r"Untersuche, wie der Ollama-Client in src\infrastructure\ai\ollama_client.py Abbrüche behandelt.") == [
        "src/infrastructure/ai/ollama_client.py"]
    assert genannte_pfade("Schau dir ./app.py und app.py an.") == ["app.py"]
    assert fragt_um_erlaubnis_statt_zu_lesen("* Kann ich den Code in `src/infrastructure/ai/ollama_client.py` lesen und analysieren?")
    assert fragt_um_erlaubnis_statt_zu_lesen("Um das zu analysieren, benötige ich den Code selbst.")
    assert not fragt_um_erlaubnis_statt_zu_lesen("Soll ich die Änderung jetzt umsetzen?")
    assert not fragt_um_erlaubnis_statt_zu_lesen("Ich habe src/a.py gelesen: chat() prüft den Abbruch in Zeile 12.")


def _analyse_lauf(tmp_path, antworten, aufgabe):
    class Client:
        def __init__(self):
            self.anfragen = []

        def chat(self, model, messages, **kwargs):
            self.anfragen.append([dict(n) for n in messages])
            return antworten.pop(0) if len(antworten) > 1 else antworten[0]

    client = Client()
    ergebnis = CodingOrchestrator(client, FakeRouter()).run(
        aufgabe, RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s"), effort=EffortLevel.NORMAL,
    )
    return ergebnis, client


def test_projektanalyse_ohne_lesen_der_genannten_datei_bekommt_eine_korrekturrunde(tmp_path):
    """Live 17.11. (llama3.2): eine Suche ohne Treffer, dann „Kann ich den Code in … lesen?“ – trotzdem
    completed. Jetzt: Korrekturrunde im selben Verlauf; liest das Modell die Datei, ist die Analyse erfüllt."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "client.py").write_text(
        "def chat(cancel):\n    if cancel.is_set():\n        raise RuntimeError('abgebrochen')\n", encoding="utf-8")
    antworten = [
        {"message": {"tool_calls": [_aufruf("search_text", {"query": "Abbruchbehandlung"})]}},
        {"message": {"content": "Leider keine Hinweise gefunden. Kann ich den Code in src/client.py lesen und analysieren?"}},
        {"message": {"tool_calls": [_aufruf("read_file", {"relative_path": "src/client.py"})]}},
        {"message": {"content": "src/client.py, Zeilen 2–3: chat() prüft cancel.is_set() und wirft RuntimeError('abgebrochen')."}},
    ]
    ergebnis, client = _analyse_lauf(tmp_path, antworten, "Untersuche, wie src/client.py Abbrüche behandelt.")
    assert ergebnis.status == "completed" and ergebnis.changed_paths == ()
    assert "Korrekturrunde: ausdrücklich genannte Datei nicht gelesen: src/client.py" in ergebnis.answer
    assert [aufruf["tool"] for aufruf in ergebnis.tool_calls] == ["search_text", "read_file"]
    korrektur = client.anfragen[2][-1]["content"]                     # derselbe Verlauf + Korrekturauftrag
    assert "Read src/client.py with read_file now" in korrektur and "do not ask for permission" in korrektur
    assert "RuntimeError('abgebrochen')" in ergebnis.answer


def test_projektanalyse_bleibt_bei_rueckfrage_statt_lesen_failed(tmp_path):
    (tmp_path / "client.py").write_text("x = 1\n", encoding="utf-8")
    rueckfrage = {"message": {"content": "Ich habe nichts Relevantes gefunden. Kann ich die Datei client.py öffnen und untersuchen?"}}
    ergebnis, client = _analyse_lauf(tmp_path, [rueckfrage], "Untersuche den Fehler in client.py.")
    assert len(client.anfragen) == 2                                   # genau eine Korrekturrunde
    assert ergebnis.status == "failed"
    assert "Nicht erfüllt: ausdrücklich genannte Datei nicht gelesen: client.py" in ergebnis.answer
    assert ergebnis.task_state["last_error"]["type"] == "TASK_NOT_FULFILLED"


def test_dateisuche_ohne_treffer_ist_erfuellt_auch_wenn_ein_geratener_leseversuch_scheitert():
    """Live 17.11. (llama3.2): search_notes ohne Treffer, danach read_note mit geratener ID → NOT_FOUND. Vorher
    „Aktion fehlgeschlagen“, obwohl die Suche – die eigentliche Aufgabe – lief. Jetzt completed + sichtbarer Hinweis."""
    frage = "Suche meine Mitschrift zur Industrialisierung."
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Industrialisierung"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": "Industrialisierung"}, 2)]),
        _antwort("Ich habe keine Mitschrift zur Industrialisierung gefunden."),
    )

    def ergebnis(name, argumente):
        if name == "search_notes":
            return {"success": True, "status": "success", "result": "Keine passenden Notizen."}
        return {"success": False, "status": "failed", "result": None,
                "error": {"type": "NOT_FOUND", "message": "Note Industrialisierung was not found", "recoverable": True}}

    abschluss, _ = _chat(frage, runtime, _executor(ergebnis, DLiveInternalTools().tool_schemas_for_request(frage), []))
    assert abschluss["status"] == "completed"
    # F21 Stufe 1 (21.11.): Bei Titelfragen ohne gelesene Notiz ersetzt das tatsächliche Suchergebnis den Modelltext
    # (live erfanden beide Modelle hier Inhalte); vorher stand hier der Modelltext.
    assert abschluss["answer"].startswith("Ergebnis der Notizsuche (nur Titel")
    assert "Notizsuche „Industrialisierung“: keine passende Notiz gefunden" in abschluss["answer"]
    assert "Nicht alle Werkzeugaufrufe waren erfolgreich" in abschluss["answer"]
    assert [fehler["type"] for fehler in abschluss["errors"]] == ["NOT_FOUND"]


def test_datei_analyse_mit_gescheitertem_lesen_bleibt_failed():
    """Gegenprobe: Für eine Datei-ANALYSE ist das Lesen die Aufgabe – ein erfolgreiches Suchen genügt nicht."""
    frage = "Fasse meine Notizen zu KI zusammen."
    assert klassifiziere(frage).typ is Aufgabentyp.DATEI_ANALYSE
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "KI"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": "ki-1"}, 2)]),
        _antwort("Deine Notizen zu KI behandeln neuronale Netze."),
    )

    def ergebnis(name, argumente):
        if name == "search_notes":
            return {"success": True, "status": "success", "result": [{"id": "ki-1", "titel": "KI"}]}
        return {"success": False, "status": "failed", "result": None,
                "error": {"type": "NOT_FOUND", "message": "Note ki-1 was not found", "recoverable": True}}

    abschluss, _ = _chat(frage, runtime, _executor(ergebnis, DLiveInternalTools().tool_schemas_for_request(frage), []))
    assert abschluss["status"] == "failed" and "nicht als erledigt gewertet" in abschluss["answer"]


# ================================================================== F14: Recovery nach Wiederholungsstopp
def _wiederholungs_agent(tmp_path, antworten):
    """Coder-Phase direkt über _run_agent: liefert die vorbereiteten Antworten der Reihe nach."""
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    toolbox = CodingToolbox(RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s"), approval=lambda aktion, detail: True)

    class Client:
        def __init__(self):
            self.aufrufe = []

        def chat(self, model, messages, **kwargs):
            self.aufrufe.append({"nachrichten": [dict(n) for n in messages], "tools": kwargs.get("tools")})
            return antworten.pop(0) if len(antworten) > 1 else antworten[0]

    client = Client()
    antwort, _ = CodingOrchestrator(client, router=None)._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.CODER), task="Change only app.py: set VALUE = 2",
        toolbox=toolbox, effort=EffortLevel.NORMAL, read_only=False, cancel_event=threading.Event(),
        on_token=None, events=[], progress=None,
    )
    return antwort, client, toolbox


def test_f14_nach_wiederholungsstopp_bleibt_die_aenderung_moeglich(tmp_path):
    """Live 17.11.: Der Coder las app.py wiederholt → Wiederholungsstopp → Abschluss OHNE Werkzeuge → die
    Änderung war unmöglich (häufigste E2E-Fehlerursache). Jetzt: genau eine Korrekturrunde MIT Werkzeugen."""
    lesen = {"message": {"tool_calls": [_aufruf("read_file", {"relative_path": "app.py"})]}}
    aendern = {"message": {"tool_calls": [_aufruf("apply_text_edit", {"path": "app.py", "old_text": "VALUE = 1", "new_text": "VALUE = 2"})]}}
    antwort, client, toolbox = _wiederholungs_agent(tmp_path, [lesen, lesen, lesen, aendern, {"message": {"content": "VALUE ist jetzt 2."}}])
    assert (tmp_path / "app.py").read_text(encoding="utf-8") == "VALUE = 2\n" and toolbox.edited_paths == ["app.py"]
    korrektur = client.aufrufe[3]
    assert "Stop repeating read_file" in korrektur["nachrichten"][-1]["content"] and korrektur["tools"]
    assert "Wiederholter identischer Werkzeugaufruf gestoppt" not in antwort and antwort == "VALUE ist jetzt 2."
    assert [eintrag["tool"] for eintrag in toolbox.call_log].count("read_file") == 3     # 1 ausgeführt, 2 aus dem Cache


def test_f14_ignoriert_das_modell_die_korrektur_endet_der_lauf_begrenzt_und_ehrlich(tmp_path):
    lesen = {"message": {"tool_calls": [_aufruf("read_file", {"relative_path": "app.py"})]}}
    behauptung = {"message": {"content": "Die Funktion in `app.py` wurde bereits aktualisiert."}}
    antwort, client, toolbox = _wiederholungs_agent(tmp_path, [lesen, lesen, lesen, lesen, behauptung])
    assert len(client.aufrufe) == 5                                    # 3 Runden + 1 Korrektur + 1 Abschluss
    assert sum("Stop repeating" in str(a["nachrichten"][-1].get("content")) for a in client.aufrufe) == 1   # genau 1×
    assert client.aufrufe[-1]["tools"] is None                         # Abschluss ohne Werkzeuge wie bisher
    assert toolbox.edited_paths == [] and (tmp_path / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"
    assert antwort.startswith("Wiederholter identischer Werkzeugaufruf gestoppt.")
    assert "Nicht ausgeführt" in antwort and "wurde bereits aktualisiert" not in antwort    # keine falsche Erfolgsmeldung


def test_f14_textende_ohne_aenderung_bekommt_eine_korrekturrunde(tmp_path):
    """Live 18.11. (E2E): Der Coder antwortete „erfüllt die Anforderung bereits“, ohne etwas zu ändern – Ende ohne
    Versuch. Jetzt dieselbe EINE Korrekturrunde; ändert das Modell dann, ist die Aufgabe erledigt."""
    behauptung = {"message": {"content": "Die Funktion erfüllt die Anforderung bereits, keine Änderung nötig."}}
    aendern = {"message": {"tool_calls": [_aufruf("apply_text_edit", {"path": "app.py", "old_text": "VALUE = 1", "new_text": "VALUE = 2"})]}}
    antwort, client, toolbox = _wiederholungs_agent(tmp_path, [behauptung, aendern, {"message": {"content": "VALUE ist jetzt 2."}}])
    assert toolbox.edited_paths == ["app.py"] and antwort == "VALUE ist jetzt 2."
    assert "You answered without changing any file" in client.aufrufe[1]["nachrichten"][-1]["content"]
    assert client.aufrufe[1]["tools"]                                      # Korrekturrunde MIT Werkzeugen


def test_f14_hoechstens_eine_korrekturrunde_pro_lauf(tmp_path):
    """Wiederholungs- und Textende-Korrektur teilen sich das Budget: nie mehr als eine Korrekturrunde je Lauf."""
    lesen = {"message": {"tool_calls": [_aufruf("read_file", {"relative_path": "app.py"})]}}
    text = {"message": {"content": "Keine Änderung nötig."}}
    antwort, client, toolbox = _wiederholungs_agent(tmp_path, [lesen, lesen, lesen, text])
    korrekturen = [a for a in client.aufrufe if "Stop repeating" in str(a["nachrichten"][-1].get("content"))
                   or "You answered without changing" in str(a["nachrichten"][-1].get("content"))]
    assert len(korrekturen) == 1 and toolbox.edited_paths == [] and len(client.aufrufe) == 4
    assert antwort == "Keine Änderung nötig."                                # ehrlich: nichts geändert → Status failed


def test_f14_lesende_phase_behaelt_den_abschluss_ohne_werkzeuge(tmp_path):
    """Gegenprobe: In einer nur lesenden Phase gibt es nichts zu ändern – dort bleibt es beim bisherigen Stopp."""
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    toolbox = CodingToolbox(RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s"))
    lesen = {"message": {"tool_calls": [_aufruf("read_file", {"relative_path": "app.py"})]}}
    aufrufe = []

    class Client:
        def chat(self, model, messages, **kwargs):
            aufrufe.append(kwargs.get("tools"))
            return lesen if len(aufrufe) < 4 else {"message": {"content": "app.py setzt VALUE auf 1."}}

    antwort, _ = CodingOrchestrator(Client(), router=None)._run_agent(
        decision=SimpleNamespace(model="fake", role=AgentRole.REPOSITORY_ANALYST), task="Untersuche app.py",
        toolbox=toolbox, effort=EffortLevel.NORMAL, read_only=True, cancel_event=threading.Event(),
        on_token=None, events=[], progress=None,
    )
    assert len(aufrufe) == 4 and aufrufe[-1] is None and antwort.startswith("Wiederholter identischer Werkzeugaufruf gestoppt.")


def test_f14_chat_bekommt_nach_wiederholung_eine_korrekturrunde_fuer_die_aktion():
    frage = "Trage in meinen Lernplan Mathe zwei Lernschritte ein: Brüche und Prozente."
    assert klassifiziere(frage).typ is Aufgabentyp.MEHRSTUFIG
    liste = _aufruf("list_learning_plans", {}, 1)
    runtime = Skript(
        _antwort(calls=[liste]), _antwort(calls=[liste]), _antwort(calls=[liste]),
        _antwort(calls=[_aufruf("add_learning_steps", {"plan_id": "m1", "steps": [{"text": "Brüche"}, {"text": "Prozente"}]}, 2)]),
        _antwort("Ich habe 2 Lernschritte zum Lernplan Mathe hinzugefügt."),
    )
    aufgerufen = []

    def ergebnis(name, argumente):
        if name == "list_learning_plans":
            return {"success": True, "status": "success", "result": [{"id": "m1", "name": "Mathe"}]}
        return {"success": True, "status": "success", "result": {"plan_id": "m1", "hinzugefuegt": 2}}

    schemas = [_schema("list_learning_plans"), _schema("add_learning_steps", {"plan_id": {"type": "string"}, "steps": {"type": "array"}}, ("plan_id", "steps"))]
    abschluss, _ = _chat(frage, runtime, _executor(ergebnis, schemas, aufgerufen))
    assert [name for name, _ in aufgerufen] == ["list_learning_plans", "add_learning_steps"]   # Liste nur 1× ausgeführt
    assert "eine Korrekturrunde mit Werkzeugen" in " ".join(abschluss["hinweise"])
    assert "Du hast list_learning_plans erneut" in runtime.anfragen[3]["question"]
    assert abschluss["status"] == "completed"


@pytest.mark.parametrize("eigene_testlaeufe", [1, 2])
def test_f14_status_verified_wenn_der_coder_die_tests_schon_selbst_ausgefuehrt_hat(tmp_path, eigene_testlaeufe):
    """Live 18.11. (E2E): Änderung gemacht, Tests vom Coder ausgeführt (Exit-Code 0) – trotzdem „blocked“. Ursache: Die
    Verifikation des Orchestrators bekam für denselben Testlauf im unveränderten Stand ein Cache-Ergebnis (1× vorher)
    bzw. eine Wiederholungssperre (2× vorher) ohne Rückgabecode → „changed_unverified“. Der Status muss dem
    tatsächlichen Stand entsprechen (F14)."""
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text(
        "from pathlib import Path\n\ndef test_value():\n    assert 'VALUE = 2' in Path('app.py').read_text(encoding='utf-8')\n",
        encoding="utf-8")
    testlauf = {"message": {"tool_calls": [_aufruf("run_tests", {"paths": ["tests/test_app.py"]})]}}
    antworten = [{"message": {"tool_calls": [_aufruf("apply_text_edit", {"path": "app.py", "old_text": "VALUE = 1", "new_text": "VALUE = 2"})]}},
                 *[testlauf] * eigene_testlaeufe, {"message": {"content": "VALUE ist 2, Tests grün."}}]

    class Client:
        def chat(self, model, messages, **kwargs):
            return antworten.pop(0) if len(antworten) > 1 else antworten[0]

    ergebnis = CodingOrchestrator(Client(), FakeRouter()).run(
        "Change only app.py: set VALUE = 2 in app.py", RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s"),
        effort=EffortLevel.QUICK, approval=lambda aktion, detail: True,
    )
    assert ergebnis.test_returncode == 0, ergebnis.answer
    assert ergebnis.status == "verified", ergebnis.answer
    assert sum(1 for eintrag in ergebnis.tool_calls if eintrag["tool"] == "run_tests" and eintrag["status"] == "success"
               and not (eintrag.get("result") or {}).get("cached")) == 1                    # Tests nur EINMAL ausgeführt


def test_f14_behauptungsfilter_erkennt_code_behauptungen():
    from src.infrastructure.ai.tool_call_parsing import contains_unverified_action_claim as behauptet

    assert behauptet("Die Funktion `normalize_name` in `src/name_utils.py` wurde bereits aktualisiert, um Leerzeichen zu entfernen.")
    assert behauptet("Ich habe src/app.py angepasst.")
    assert not behauptet("Der Code wurde nicht geändert.")
    assert not behauptet("Um normalize_name zu ändern, würde man den Code wie folgt ändern:")
    # live 18.11. (E2E, Abschluss nach Wiederholungsstopp – nichts war geändert):
    assert behauptet("Da die Änderung bereits erfolgreich durchgeführt wurde, kann ich jetzt die Tests ausführen.")
    assert not behauptet("Die Änderung wurde nicht durchgeführt.")


def _review_lauf(tmp_path, zweites_review):
    """Änderungsauftrag mit einem unabhängigen Prüfer: Coder ändert, Review 1 fordert Änderungen,
    Korrekturrunde, Review 2 (zustimmend oder weiter ablehnend)."""
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    bearbeiten = {"message": {"tool_calls": [_aufruf("apply_text_edit", {"path": "app.py", "old_text": "VALUE = 1", "new_text": "VALUE = 2"})]}}
    befund = json.dumps({"status": "changes_requested", "findings": [{"severity": "high", "path": "app.py", "description": "Kommentar fehlt"}]})

    class Client:
        def __init__(self):
            self.coder = [bearbeiten, {"message": {"content": "VALUE ist jetzt 2."}}, {"message": {"content": "Befund geprüft."}}]
            self.reviews = [befund, zweites_review]

        def chat(self, model, messages, **kwargs):
            if model == "review":
                return {"message": {"content": self.reviews.pop(0)}}
            return self.coder.pop(0) if len(self.coder) > 1 else self.coder[0]

    class Router(FakeRouter):
        def reviewer_models(self, effort, *, implementation_model):
            return (SimpleNamespace(model="review", role=AgentRole.REVIEWER),)

    return CodingOrchestrator(Client(), Router()).run(
        "Change only app.py: set VALUE = 2 in app.py", RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s"),
        effort=EffortLevel.QUICK, approval=lambda aktion, detail: True,
    )


def test_nach_korrektur_zaehlt_das_letzte_review(tmp_path):
    """Vorher zählten für den Endstatus ALLE Reviews – auch das überholte erste. Eine Korrekturrunde
    mit zustimmendem zweiten Review endete trotzdem in „review_findings“."""
    ergebnis = _review_lauf(tmp_path, json.dumps({"status": "approve", "findings": []}))
    assert ergebnis.status == "verified"
    assert len(ergebnis.reviews) == 2                                  # Verlauf bleibt vollständig sichtbar


def test_bleibt_der_pruefer_bei_seinem_befund_bleibt_der_status_review_findings(tmp_path):
    hoch = json.dumps({"status": "changes_requested", "findings": [{"severity": "high", "path": "app.py", "description": "Kommentar fehlt"}]})
    assert _review_lauf(tmp_path, hoch).status == "review_findings"   # das Review-Tor wird nicht abgeschwächt


def test_nicht_freigegebenes_werkzeug_wird_auch_bei_anderen_freigaben_nie_ausgefuehrt():
    """Sicherheitsregel: Freigegeben ist nur search_todos; ruft das Modell beharrlich create_todo auf,
    wird nichts ausgeführt – nach begrenzten Rückmeldungen endet die Aufgabe als blocked."""
    runtime = Skript(_antwort(calls=[_aufruf("create_todo", {"titel": "heimlich"})]))
    aufgerufen = []
    executor = _executor(lambda *a: {"success": True, "status": "success", "result": "x", "error": None},
                         [_schema("search_todos", {"query": {"type": "string"}}, ["query"])], aufgerufen)
    abschluss, _ = _chat("Suche Todo Bio", runtime, executor)
    assert aufgerufen == []
    assert abschluss["status"] == "blocked" and abschluss["errors"][0]["type"] == "TOOL_NOT_ALLOWED"
    assert len(runtime.anfragen) == grenzen_fuer(EffortLevel.NORMAL).max_formatfehler + 1
    assert all("NICHT ausgeführt" in str(n.get("content")) for n in runtime.anfragen[-1]["history"] if n.get("role") == "user" and n.get("content") != "Suche Todo Bio")


FAKTENAUFGABE = (
    "Nenne zu jedem Punkt die Jahreszahl und eine kurze Angabe, jeweils in einer eigenen Zeile: "
    "1. Veröffentlichung des Kommunistischen Manifests, 2. erster Band von „Das Kapital“, 3. Beginn des "
    "Sozialistengesetzes, 4. Ende des Sozialistengesetzes, 5. Krankenversicherungsgesetz, 6. Unfallversicherungsgesetz, "
    "7. Invaliditäts- und Altersversicherungsgesetz, 8. Gründung des ADAV und durch wen, 9. seit wann die Partei den Namen SPD trägt."
)


def test_nummerierte_punkte_sind_teilaufgaben_formatvorgaben_nicht():
    """Live gefunden: „1.“ trennte den Satz, und „jeweils in einer eigenen Zeile“ galt als Thema – vollständige
    Antworten wurden als unvollständig gewertet (Status failed + überflüssige Ergänzungsrunde)."""
    teile = klassifiziere(FAKTENAUFGABE).teilaufgaben
    assert len(teile) == 9 and teile[0] == "Veröffentlichung des Kommunistischen Manifests" and teile[-1].endswith("SPD trägt")
    antwort = ("1. 1848 Kommunistisches Manifest\n2. 1867 Das Kapital\n3. 1878 Sozialistengesetz\n4. 1890 Ende des Gesetzes\n"
               "5. 1883 Krankenversicherungsgesetz\n6. 1884 Unfallversicherungsgesetz\n7. 1889 Invaliditäts- und Altersversicherung\n"
               "8. 1863 ADAV durch Ferdinand Lassalle\n9. 1890 Name SPD")
    for _ in range(5):                                                # deterministisch, unabhängig von Hash-Reihenfolgen
        assert fehlende_teilaufgaben(antwort, teile) == []
    assert fehlende_teilaufgaben(antwort.replace("9. 1890 Name SPD", ""), teile) == [teile[-1]]


def test_sicherheitsreview_blockiert_weiterhin_bei_jedem_befund():
    """Sicherheitsregel: Der Schwerefilter gilt nur fürs Code-Review. Ein Sicherheitsbefund blockiert immer
    (wie vor der Reparatur) – auch mit niedriger Schwere."""
    niedrig = json.dumps({"status": "changes_requested", "findings": [{"severity": "low", "path": "a.py", "description": "Pfad wird nicht geprüft"}]})
    assert _review_requests_changes(niedrig, sicherheit=True) is True
    assert _review_requests_changes(niedrig) is False
    assert _review_requests_changes(json.dumps({"status": "approve", "findings": []}), sicherheit=True) is False


def test_niedriger_sicherheitsbefund_haelt_den_lauf_auf_review_findings(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    bearbeiten = {"message": {"tool_calls": [_aufruf("apply_text_edit", {"path": "app.py", "old_text": "VALUE = 1", "new_text": "VALUE = 2"})]}}
    zustimmung = json.dumps({"status": "approve", "findings": []})
    sicherheit = json.dumps({"status": "changes_requested", "findings": [{"severity": "low", "path": "app.py", "description": "Eingabe ungeprüft"}]})

    class Client:
        def __init__(self):
            self.coder = [bearbeiten, {"message": {"content": "VALUE ist jetzt 2."}}, {"message": {"content": "Geprüft."}}]

        def chat(self, model, messages, **kwargs):
            if model == "review":
                return {"message": {"content": zustimmung}}
            if model == "security":
                return {"message": {"content": sicherheit}}
            if kwargs.get("response_format"):                       # Planer (Aufwand Maximal)
                return {"message": {"content": json.dumps({"objective": "x", "steps": ["a"], "files_to_inspect": []})}}
            if "apply_text_edit" not in {s["function"]["name"] for s in kwargs.get("tools") or []}:
                return {"message": {"content": "Analyse: app.py setzt VALUE = 1."}}   # nur lesende Analysephase
            return self.coder.pop(0) if len(self.coder) > 1 else self.coder[0]

    class Router(FakeRouter):
        def route(self, role, effort, **kwargs):
            if role is AgentRole.SECURITY_REVIEWER:
                return SimpleNamespace(model="security", role=role)
            return super().route(role, effort, **kwargs)

        def reviewer_models(self, effort, *, implementation_model):
            return (SimpleNamespace(model="review", role=AgentRole.REVIEWER),)

    ergebnis = CodingOrchestrator(Client(), Router()).run(
        "Change only app.py: set VALUE = 2 in app.py", RepositoryWorkspace(tmp_path, state_dir=tmp_path / "s"),
        effort=EffortLevel.MAXIMAL, approval=lambda aktion, detail: True,
    )
    assert ergebnis.status == "review_findings"
