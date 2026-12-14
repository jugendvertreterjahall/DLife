"""E26 Paket 3 – mehrstufige DLive-Aufträge (Jarvis-V1 C, 08.12.2026).

Vorher: Das Routing bot nur die Werkzeuge EINER erkannten Absicht an, und der Chat endete nach dem ersten erfolgreichen
Schreibwerkzeug mit dessen Bestätigung. „Lege ein ToDo A an und trage einen Termin B ein“ meldete also „erledigt“,
obwohl der Termin fehlte; „Lies meine Notiz X und lege daraus ToDos an“ bekam nur die Lesewerkzeuge.
Jetzt: Die Anfrage wird in Schritte zerlegt (jeder Teil muss für sich eine erkannte DLive-Absicht sein, mindestens einer
schreibt); angeboten werden die Werkzeuge aller Schritte; „erledigt“ erst, wenn JEDER Schritt sein Zielwerkzeug
erfolgreich ausgeführt hat; sonst eine Korrekturrunde und danach ehrlich „nur teilweise erledigt“ mit Liste.
Jedes Werkzeug bekommt den Wortlaut SEINES Schritts als Anfrage (Tagesangaben gelten je Schritt).

Nachweisarten: Logik · echte Werkzeuge auf Wegwerfdaten · echter Chat-Pfad mit ATTRAPPEN-Modell (kein Live-Modell).
"""
from __future__ import annotations

import queue
import threading
from types import SimpleNamespace

import pytest

from Kalender.kalender_manager import KalenderManager
from Kalender.kalender_utils import berlin_heute, datum_aus_natuerlicher_angabe
from src.application.services.coding_agent_session import CodingAgentSession
from src.application.services.note_service import NoteDTO, NoteService
from src.application.services.todo_service import ToDoDTO, ToDoService
from src.infrastructure.ai import dlive_absicht
from src.infrastructure.ai.agentensteuerung import KORREKTUR_SCHRITTE_OFFEN
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp, klassifiziere
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.database.repository import DatabaseManager


@pytest.fixture(autouse=True)
def datenordner(tmp_path, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    yield tmp_path
    DatabaseManager.reset()


@pytest.fixture
def werkzeuge(tmp_path):
    tools = DLiveInternalTools()
    tools.calendar_manager = KalenderManager(
        kalender_ordner=tmp_path / "kalender", todo_ordner=tmp_path / "todos", hobby_ordner=tmp_path / "hobby",
        lernplan_ordner=tmp_path / "lernplan", todo_service=tools.todo_service,
    )
    return tools


def _tag(angabe):
    return datum_aus_natuerlicher_angabe(angabe, heute=berlin_heute(), allow_bare_weekday=True)


def _todo(titel, **felder):
    return ToDoService().add_todo(ToDoDTO(titel=titel, **felder))


def _todos():
    return {t.titel: t for s in ("aktiv", "erledigt") for t in ToDoService().get_all_todos(status=s)}


def _arten(frage):
    return [s.art for s in dlive_absicht.schritte(frage)]


def _namen(frage):
    return sorted(s["function"]["name"] for s in DLiveInternalTools().tool_schemas_for_request(frage))


def _chat(frage, runtime, executor, effort=EffortLevel.NORMAL):
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.runtime = runtime
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}
    session.pending_direct_action = None
    session._run_chat(frage, effort, "fake", [], executor, threading.Event())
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
    def __init__(self, *antworten):
        self.antworten = list(antworten)
        self.anfragen = []

    def answer(self, question, **kwargs):
        self.anfragen.append({"question": question, **kwargs})
        return self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]


def _executor(frage, tools, aufgerufen=None):
    def executor(name, argumente):
        if aufgerufen is not None:
            aufgerufen.append(name)
        return tools.execute_result(name, argumente, user_request=frage)
    executor.tool_schemas = tools.tool_schemas_for_request(frage)
    executor.direct_intent = DLiveInternalTools.direct_action_for_request(frage)
    return executor


# ================================================================== Logik: Schritte erkennen
@pytest.mark.parametrize("frage, erwartet", [
    ("Lies meine Notiz Einkauf und lege daraus ToDos an", ["notiz_lesen", "todo_anlegen"]),
    ("Lege ein ToDo Zahnarzt anrufen an und trage einen Termin Zahnarzt am Freitag um 10 Uhr ein",
     ["todo_anlegen", "termin_anlegen"]),
    ("Hake das ToDo Einkaufen ab und verschiebe das ToDo Bio lernen auf Freitag", ["todo_erledigen", "todo_aendern"]),
    ("Verschiebe das ToDo Einkaufen auf Freitag und das ToDo Bio lernen auf Montag", ["todo_aendern", "todo_aendern"]),
    ("Welche Termine habe ich morgen? Lege dann ein ToDo Vorbereitung an", ["termine_uebersicht", "todo_anlegen"]),
    ("Verschiebe den Termin Zahnarzt auf Freitag, danach lösche das ToDo Zahnarzt anrufen",
     ["termin_aendern", "todo_loeschen"]),
    ("Lege ein ToDo Wäsche an und füge meiner Notiz Einkauf hinzu: Milch und Eier", ["todo_anlegen", "notiz_anhaengen"]),
])
def test_schritte_werden_erkannt(frage, erwartet):
    assert _arten(frage) == erwartet


@pytest.mark.parametrize("frage", [
    "Lege ein ToDo Milch und Eier kaufen an",                     # „und“ im Titel – kein zweiter Auftrag
    "Füge meiner Notiz Einkauf hinzu: Milch und Eier",            # Text nach „: “ wird nie zerlegt
    "Welche ToDos und Termine habe ich morgen?",                  # nur lesend → bleibt die kombinierte Übersicht
    "Was ist Photosynthese und wie funktioniert sie?",
    "Lege ein ToDo „Brot und Butter“ an",
    "Lösche alle ToDos und lege ein ToDo Neu an",                 # Massenlöschung ist kein Schritt
    "Hake das ToDo Einkaufen ab und erkläre mir die Photosynthese",   # ein Teil ist keine DLive-Absicht
])
def test_keine_mehrstufigkeit(frage):
    assert dlive_absicht.schritte(frage) == []


def test_hoechstens_vier_schritte():
    frage = ("Lege ein ToDo A an und lege ein ToDo B an und lege ein ToDo C an und lege ein ToDo D an "
             "und lege ein ToDo E an")
    assert dlive_absicht.schritte(frage) == []


def test_routing_klassifikation_und_direktpfad():
    frage = "Lies meine Notiz Einkauf und lege daraus ToDos an"
    assert _namen(frage) == ["create_todo", "read_note", "search_notes"]
    profil = klassifiziere(frage)
    assert profil.typ is Aufgabentyp.MEHRSTUFIG
    assert profil.als_dict()["schritte"] == ["Lies meine Notiz Einkauf", "lege daraus ToDos an"]
    assert DLiveInternalTools.direct_action_for_request(frage) is None       # kein Direktanlegen nur des ersten Teils
    termin = "Lege ein ToDo Zahnarzt anrufen an und trage einen Termin Zahnarzt am Freitag um 10 Uhr ein"
    schema = next(s for s in DLiveInternalTools().tool_schemas_for_request(termin)
                  if s["function"]["name"] == "create_calendar_event")
    assert "startzeit" in schema["function"]["parameters"]["properties"]   # Felder je Schritt wie bisher gefiltert


def test_tagesangabe_gilt_je_schritt(werkzeuge):
    frage = "Lege ein ToDo Unterlagen holen für morgen an und trage einen Termin Bank am Freitag ein"
    ergebnis = werkzeuge.execute_result("create_calendar_event", {"titel": "Bank", "datum": _tag("morgen").isoformat()},
                                        user_request=frage)
    assert ergebnis["success"] is True and ergebnis["result"]["datum"] == _tag("Freitag").isoformat()


def test_gleiches_werkzeug_in_zwei_schritten_bekommt_den_passenden_wortlaut(werkzeuge):
    einkaufen, bio = _todo("Einkaufen"), _todo("Bio lernen")
    frage = "Verschiebe das ToDo Einkaufen auf Freitag und das ToDo Bio lernen auf Montag"
    assert werkzeuge.execute_result("update_todo", {"todo_id": bio, "datum": "Freitag"}, user_request=frage)["success"]
    assert werkzeuge.execute_result("update_todo", {"todo_id": einkaufen, "datum": "Montag"}, user_request=frage)["success"]
    assert (_todos()["Einkaufen"].datum, _todos()["Bio lernen"].datum) == (_tag("Freitag").isoformat(),
                                                                          _tag("Montag").isoformat())


# ================================================================== Abläufe: echter Chat-Pfad, ATTRAPPE
def test_ablauf_todo_und_termin(werkzeuge):
    frage = "Lege ein ToDo Zahnarzt anrufen an und trage einen Termin Zahnarzt am Freitag um 10 Uhr ein"
    runtime = Skript(
        _antwort(calls=[_aufruf("create_todo", {"titel": "Zahnarzt anrufen"}, 1)]),
        _antwort(calls=[_aufruf("create_calendar_event", {"titel": "Zahnarzt", "datum": "Freitag", "startzeit": "10:00"}, 2)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed" and len(runtime.anfragen) == 2
    zeilen = abschluss["answer"].splitlines()
    assert zeilen[0] == "Alle 2 Schritte erledigt:"
    assert zeilen[1] == "1. ToDo „Zahnarzt anrufen“ erstellt"
    assert zeilen[2].startswith("2. Kalendereintrag erstellt: Zahnarzt am ") and "um 10:00" in zeilen[2]
    assert abschluss["aufgabe"]["typ"] == "mehrstufiger_agentenauftrag"
    termine = [e for _, e in werkzeuge.calendar_manager.alle_events_roh()]
    assert [(e["titel"], e["datum"], e["startzeit"]) for e in termine] == [("Zahnarzt", _tag("Freitag").isoformat(), "10:00")]
    assert set(_todos()) == {"Zahnarzt anrufen"}


def test_ablauf_notiz_lesen_und_todos_daraus(werkzeuge):
    note_id = NoteService().add_note(NoteDTO(titel="Einkauf", inhalt="Milch\nEier"))
    frage = "Lies meine Notiz Einkauf und lege daraus ToDos an"
    aufgerufen = []
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Einkauf"}, 1)]),
        _antwort(calls=[_aufruf("read_note", {"note_id": f"id={note_id}"}, 2)]),
        _antwort(calls=[_aufruf("create_todo", {"titel": "Milch kaufen", "todos": ["Milch kaufen", "Eier kaufen"],
                                                "anzahl": 2}, 3)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge, aufgerufen))
    assert abschluss["status"] == "completed", abschluss
    assert aufgerufen == ["search_notes", "read_note", "create_todo"]
    zeilen = abschluss["answer"].splitlines()
    assert zeilen[1] == "1. Notiz „Einkauf“ gelesen (10 Zeichen)"
    assert zeilen[2] == "2. 2 ToDos erstellt: „Milch kaufen“, „Eier kaufen“"
    assert set(_todos()) == {"Milch kaufen", "Eier kaufen"}


def test_ablauf_zwei_aenderungen_desselben_werkzeugs(werkzeuge):
    einkaufen, bio = _todo("Einkaufen"), _todo("Bio lernen")
    frage = "Verschiebe das ToDo Einkaufen auf Freitag und das ToDo Bio lernen auf Montag"
    runtime = Skript(
        _antwort(calls=[_aufruf("update_todo", {"todo_id": einkaufen, "datum": "Freitag"}, 1),
                        _aufruf("update_todo", {"todo_id": bio, "datum": "Montag"}, 2)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed" and abschluss["answer"].startswith("Alle 2 Schritte erledigt:")
    assert (_todos()["Einkaufen"].datum, _todos()["Bio lernen"].datum) == (_tag("Freitag").isoformat(),
                                                                          _tag("Montag").isoformat())


def test_ablauf_nur_teilweise_erledigt_ist_kein_erfolg(werkzeuge):
    frage = "Lege ein ToDo Zahnarzt anrufen an und trage einen Termin Zahnarzt am Freitag um 10 Uhr ein"
    runtime = Skript(
        _antwort(calls=[_aufruf("create_todo", {"titel": "Zahnarzt anrufen"}, 1)]),
        _antwort("Erledigt! Ich habe beides eingetragen."),
        _antwort("Alles ist eingetragen."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "INCOMPLETE"
    assert runtime.anfragen[2]["question"].startswith(KORREKTUR_SCHRITTE_OFFEN.split("{", 1)[0])
    zeilen = abschluss["answer"].splitlines()
    assert zeilen[0] == "Nur 1 von 2 Schritten erledigt."
    assert "1. ToDo „Zahnarzt anrufen“ erstellt" in abschluss["answer"]
    assert "Nicht erledigt:" in zeilen and "2. „trage einen Termin Zahnarzt am Freitag um 10 Uhr ein“" in zeilen
    assert "Erledigt! Ich habe beides" not in abschluss["answer"]       # keine unbelegte Behauptung des Modells
    assert werkzeuge.calendar_manager.alle_events_roh() == []


def test_ablauf_vier_schritte_bekommen_genug_werkzeugaufrufe(werkzeuge):
    ids = {titel: _todo(titel) for titel in ("A1", "B2", "C3", "D4")}
    frage = "Hake das ToDo A1 ab und hake das ToDo B2 ab und hake das ToDo C3 ab und hake das ToDo D4 ab"
    antworten = []
    for nummer, titel in enumerate(ids, start=1):
        antworten.append(_antwort(calls=[_aufruf("search_todos", {"query": titel}, 2 * nummer - 1)]))
        antworten.append(_antwort(calls=[_aufruf("complete_todo", {"todo_id": ids[titel]}, 2 * nummer)]))
    runtime = Skript(*antworten, _antwort("Sollte nicht mehr gefragt werden."))
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))      # 8 Aufrufe = Grenze NORMAL
    assert abschluss["status"] == "completed" and abschluss["answer"].startswith("Alle 4 Schritte erledigt:")
    assert {t.status for t in _todos().values()} == {"erledigt"}


# ================================================================== Befund Live Paket 3 (Qwen3.5, M1): Termintitel
@pytest.mark.parametrize("frage, titel", [
    ("trage einen Termin Zahnarzt am Freitag um 10 Uhr ein", "Zahnarzt"),
    ("Lege morgen einen Termin Zahnarzt an", "Zahnarzt"),
    ("Trage einen Termin Elternabend Schule am Montag ein", "Elternabend Schule"),
    ("Trage den Termin Training 18:00 ein", "Training"),
    ("Erstelle einen Termin am Montag um 10:30", None),               # kein Titel genannt → Modell bzw. Rückfrage
    ("Trage einen Termin beim Zahnarzt am Freitag ein", None),
    ("lege für den kommenden Montag einen Termin an mit dem titel: mal schauen", "mal schauen"),   # bisherige Regel
])
def test_termintitel_aus_der_anfrage(frage, titel):
    from src.infrastructure.ai.dlive_tools import _extract_request_title

    assert _extract_request_title(frage, calendar=True) == titel


def test_live_qwen35_genannter_termintitel_gilt_statt_des_modelltitels(werkzeuge):
    """Live (M1): „… trage einen Termin Zahnarzt am Freitag um 10 Uhr ein“ → das Modell nannte ihn „Zahnarzt Termin“."""
    ergebnis = werkzeuge.execute_result(
        "create_calendar_event", {"titel": "Zahnarzt Termin", "datum": "Freitag", "startzeit": "10:00"},
        user_request="Lege ein ToDo Zahnarzt anrufen an und trage einen Termin Zahnarzt am Freitag um 10 Uhr ein")
    assert ergebnis["success"] is True and ergebnis["result"]["titel"] == "Zahnarzt"
    # Ohne genannten Titel bleibt der des Modells.
    ohne = werkzeuge.execute_result("create_calendar_event", {"titel": "Kontrolle", "datum": "Freitag"},
                                    user_request="Trage einen Termin beim Zahnarzt am Freitag ein")
    assert ohne["result"]["titel"] == "Kontrolle"


def test_direktpfad_termin_mit_titel_und_wochentag_ohne_rueckfrage():
    absicht = DLiveInternalTools.direct_action_for_request("Lege einen Termin Zahnarzt am Freitag an")
    assert absicht["kind"] == "execute"
    assert absicht["arguments"] == {"titel": "Zahnarzt", "datum": _tag("Freitag").isoformat()}


# ================================================================== Befunde Live Paket 3 (llama3.2 M1/M3, qwen2.5 M4)
def test_live_llama_erledigter_schritt_wird_nicht_wiederholt(werkzeuge):
    """Live (M1): nach dem ersten Schritt legte das Modell dasselbe ToDo noch einmal an („Zahnarzt anrufen (2)“)."""
    frage = "Lege ein ToDo Zahnarzt anrufen an und trage einen Termin Zahnarzt am Freitag um 10 Uhr ein"
    aufgerufen = []
    runtime = Skript(
        _antwort(calls=[_aufruf("create_todo", {"titel": "Zahnarzt anrufen"}, 1)]),
        _antwort(calls=[_aufruf("create_todo", {"titel": "Zahnarzt anrufen", "beschreibung": "Termin ausmachen"}, 2)]),
        _antwort(calls=[_aufruf("create_calendar_event", {"titel": "Zahnarzt am Freitag um 10 Uhr", "datum": "Freitag",
                                                          "startzeit": "10:00"}, 3)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge, aufgerufen))
    assert abschluss["status"] == "completed" and abschluss["errors"] == []
    assert aufgerufen == ["create_todo", "create_calendar_event"]          # der zweite create_todo lief nicht
    assert set(_todos()) == {"Zahnarzt anrufen"}
    assert [e["titel"] for _, e in werkzeuge.calendar_manager.alle_events_roh()] == ["Zahnarzt"]


def test_abbruch_eines_mehrstufigen_auftrags_nennt_die_schritte(werkzeuge):
    """Live (qwen2.5 M4): Stopp wegen nicht freigegebener Werkzeuge verschwieg den schon erledigten Schritt."""
    _todo("Einkaufen")
    frage = "Lege ein ToDo Zahnarzt anrufen an und trage einen Termin Zahnarzt am Freitag um 10 Uhr ein"
    runtime = Skript(
        _antwort(calls=[_aufruf("create_todo", {"titel": "Zahnarzt anrufen"}, 1)]),
        _antwort(calls=[_aufruf("add_event", {"titel": "Zahnarzt"}, 2)]),
        _antwort(calls=[_aufruf("add_event", {"titel": "Zahnarzt", "datum": "Freitag"}, 3)]),
        _antwort(calls=[_aufruf("add_event", {"titel": "Zahnarzt", "datum": "2026-12-11"}, 4)]),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "blocked"
    assert abschluss["answer"].startswith("Nur 1 von 2 Schritten erledigt.\nErledigt:\n1. ToDo „")
    assert "nicht freigegeben" in abschluss["answer"]


# ================================================================== Befund Live Paket 3, Runde 2 (qwen2.5:7b M1)
def test_verbundene_werkzeugnamen_werden_erkannt():
    from src.infrastructure.ai.tool_call_parsing import verbundene_werkzeugnamen

    erlaubt = {"create_todo", "create_calendar_event", "search_todos"}
    assert verbundene_werkzeugnamen("create_todocreate_calendar_event", erlaubt) == ["create_todo", "create_calendar_event"]
    assert verbundene_werkzeugnamen("create_todo_create_calendar_event", erlaubt) == ["create_todo", "create_calendar_event"]
    assert verbundene_werkzeugnamen("create_todo", erlaubt) is None
    assert verbundene_werkzeugnamen("create_todos", erlaubt) is None


def test_live_qwen25_verbundener_werkzeugname_bekommt_genaue_rueckmeldung(werkzeuge):
    """Live: „create_todocreate_calendar_event“ – zwei Namen in einem Aufruf; vorher nur „unbekanntes Werkzeug“."""
    frage = "Lege ein ToDo Zahnarzt anrufen an und trage einen Termin Zahnarzt am Freitag um 10 Uhr ein"
    runtime = Skript(
        _antwort(calls=[_aufruf("create_todocreate_calendar_event", {"titel": "Zahnarzt anrufen"}, 1)]),
        _antwort(calls=[_aufruf("create_todo", {"titel": "Zahnarzt anrufen"}, 2)]),
        _antwort(calls=[_aufruf("create_calendar_event", {"titel": "Zahnarzt", "datum": "Freitag", "startzeit": "10:00"}, 3)]),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    rueckmeldung = next(n["content"] for n in runtime.anfragen[1]["history"] if "NICHT ausgeführt" in str(n.get("content")))
    assert "mehrere Werkzeugnamen zu einem verbunden (create_todo + create_calendar_event)" in rueckmeldung
    assert abschluss["status"] == "completed" and abschluss["answer"].startswith("Alle 2 Schritte erledigt:")
