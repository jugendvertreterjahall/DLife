"""E26 Paket 4 – Anlegen in natürlicher Sprache (09.12.2026).

Probe vorher (Direktpfad, ohne Modell): jeder natürliche ToDo-Satz („Lege ein ToDo Mathe lernen an“, „… für morgen an“,
„Füge ein ToDo … hinzu“) endete mit „Welchen konkreten Titel soll das Todo haben?“; „Neues ToDo: …“, „Erinnere mich …“
und „Notiere: …“ bekamen gar kein Werkzeug; bei „Termin … um 10 Uhr“ ging die Uhrzeit verloren.
Jetzt: Titel, Tag, Uhrzeit, Priorität und Erinnerung kommen aus dem Satz; Routing und Direktpfad sehen dieselben Felder
(das Hauptprogramm filtert die Argumente auf das Routing-Schema). Ohne Titel fragt Jarvis weiter nach.

Nachweisarten: Logik mit fester Uhrzeit · echte Werkzeuge auf Wegwerf-Datenbank/-Kalender · echter Chat-Direktpfad ohne
Modellaufruf.
"""
from __future__ import annotations

import queue
import threading
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from Kalender.kalender_manager import KalenderManager
from src.application.services.coding_agent_session import CodingAgentSession
from src.application.services.note_service import NoteService
from src.application.services.todo_service import ToDoService
from src.infrastructure.ai import dlive_tools
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp, klassifiziere
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.database.repository import DatabaseManager

JETZT = datetime(2026, 12, 8, 10, 0, tzinfo=ZoneInfo("Europe/Berlin"))       # Dienstag, 10:00
MORGEN, FREITAG = "2026-12-09", "2026-12-11"


@pytest.fixture(autouse=True)
def feste_zeit_und_daten(tmp_path, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    monkeypatch.setattr(dlive_tools, "berlin_now", lambda: JETZT)
    monkeypatch.setattr(dlive_tools, "berlin_heute", lambda: JETZT.date())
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


@pytest.mark.parametrize("frage, werkzeug, argumente", [
    ("Lege ein ToDo Mathe lernen an", "create_todo", {"titel": "Mathe lernen"}),
    ("Erstelle ein ToDo Wäsche waschen", "create_todo", {"titel": "Wäsche waschen"}),
    ("Lege ein ToDo Bio lernen für morgen an", "create_todo", {"titel": "Bio lernen", "datum": MORGEN}),
    ("Füge ein ToDo Zahnarzt anrufen hinzu", "create_todo", {"titel": "Zahnarzt anrufen"}),
    ("Neues ToDo: Milch kaufen", "create_todo", {"titel": "Milch kaufen"}),
    ("Lege ein ToDo an: Mathe lernen", "create_todo", {"titel": "Mathe lernen"}),
    ("Lege ein ToDo „Brot und Butter kaufen“ an", "create_todo", {"titel": "Brot und Butter kaufen"}),
    ("Erstelle ein ToDo Rechnung bezahlen bis Freitag", "create_todo", {"titel": "Rechnung bezahlen", "datum": FREITAG}),
    ("Lege ein wichtiges ToDo Steuer machen an", "create_todo", {"titel": "Steuer machen", "prioritaet": "Hoch"}),
    ("Lege ein ToDo Training um 18 Uhr an", "create_todo", {"titel": "Training", "datum": "2026-12-08", "uhrzeit": "18:00"}),
    ("Erinnere mich morgen um 9 Uhr an den Anruf bei Oma", "create_todo",
     {"titel": "Anruf bei Oma", "datum": MORGEN, "uhrzeit": "09:00", "erinnerung": f"{MORGEN} 09:00"}),
    ("Erinnere mich daran, die Rechnung zu bezahlen", "create_todo", {"titel": "Rechnung bezahlen"}),
    ("Erinnere mich in 30 Minuten an den Tee", "create_todo",
     {"titel": "Tee", "datum": "2026-12-08", "uhrzeit": "10:30", "erinnerung": "2026-12-08 10:30"}),
    ("Erinnere mich um 8 Uhr an den Müll", "create_todo",          # 8 Uhr ist heute schon vorbei → morgen
     {"titel": "Müll", "datum": MORGEN, "uhrzeit": "08:00", "erinnerung": f"{MORGEN} 08:00"}),
    ("Erinnere mich heute Abend an das Training", "create_todo", {"titel": "Training", "datum": "2026-12-08"}),
    ("Lege einen Termin Zahnarzt am Freitag um 10 Uhr an", "create_calendar_event",
     {"titel": "Zahnarzt", "datum": FREITAG, "startzeit": "10:00"}),
    ("Trag morgen um 15 Uhr Training in meinen Kalender ein", "create_calendar_event",
     {"titel": "Training", "datum": MORGEN, "startzeit": "15:00"}),
    ("Notiere: Ideen für das Referat", "create_note", {"titel": "Ideen für das Referat", "inhalt": "Ideen für das Referat"}),
    ("Erstelle eine Notiz Einkauf mit Milch und Eier", "create_note", {"titel": "Einkauf", "inhalt": "Milch und Eier"}),
])
def test_natuerliche_saetze_werden_direkt_und_vollstaendig_angelegt(frage, werkzeug, argumente):
    absicht = DLiveInternalTools.direct_action_for_request(frage)
    assert absicht["kind"] == "execute" and absicht["tool_name"] == werkzeug
    assert absicht["arguments"] == argumente
    # Das Hauptprogramm bietet das Werkzeug an und filtert die Argumente auf das Routing-Schema: nichts darf fehlen.
    werkzeuge = DLiveInternalTools()
    assert werkzeug in {s["function"]["name"] for s in werkzeuge.tool_schemas_for_request(frage)}
    if werkzeug in {"create_todo", "create_calendar_event"}:
        assert werkzeuge.filter_tool_arguments_for_request(frage, werkzeug, absicht["arguments"]) == argumente


@pytest.mark.parametrize("frage, rueckfrage", [
    ("Erstelle ein Todo", "Welchen konkreten Titel soll das Todo haben?"),
    ("Erinnere mich", "Woran soll ich dich erinnern?"),
])
def test_ohne_titel_fragt_jarvis_weiter_nach(frage, rueckfrage):
    absicht = DLiveInternalTools.direct_action_for_request(frage)
    assert absicht["kind"] == "clarification" and absicht["prompt"] == rueckfrage


@pytest.mark.parametrize("frage", ["Neues ToDo: Milch kaufen", "Notiere: Milch kaufen", "Erinnere mich morgen an den Müll"])
def test_anlegen_gilt_als_dlive_aktion(frage):
    assert klassifiziere(frage).typ is Aufgabentyp.APP_AKTION


def test_create_todo_speichert_die_erinnerung_und_prueft_das_format(werkzeuge):
    ergebnis = werkzeuge.execute_result("create_todo", {"titel": "Anruf", "datum": MORGEN, "uhrzeit": "09:00",
                                                        "erinnerung": f"{MORGEN} 09:00"})
    assert ergebnis["success"] is True
    gespeichert = ToDoService().get_all_todos(status="aktiv")[0]
    assert (gespeichert.erinnerung, gespeichert.erinnerung_gezeigt) == (f"{MORGEN} 09:00", False)
    falsch = werkzeuge.execute_result("create_todo", {"titel": "Anruf 2", "erinnerung": "morgen früh"})
    assert falsch["success"] is False and "erinnerung" in falsch["error"]["message"]


def _chat_direkt(frage, werkzeuge):
    """Echter Chat-Pfad mit dem Direkt-Ausführer wie im Hauptprogramm (Argumentfilter für create_*) – ohne Modell."""
    def executor(name, argumente):
        if name in {"create_todo", "create_calendar_event"}:
            argumente = werkzeuge.filter_tool_arguments_for_request(frage, name, argumente)
        return werkzeuge.execute_result(name, argumente, user_request=frage)
    executor.tool_schemas = werkzeuge.tool_schemas_for_request(frage)
    executor.direct_intent = DLiveInternalTools.direct_action_for_request(frage)
    executor.clarification = None
    modell = SimpleNamespace(anfragen=[], answer=lambda *a, **k: modell.anfragen.append(a) or None)
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.runtime = modell
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}
    session.pending_direct_action = None
    session._run_chat(frage, EffortLevel.NORMAL, "fake", [], executor, threading.Event())
    nachrichten = []
    while not session.messages.empty():
        nachrichten.append(session.messages.get_nowait())
    assert modell.anfragen == []                          # kein Modellaufruf nötig
    return next(n.payload for n in nachrichten if n.kind == "chat_completed")


def test_ablauf_erinnerung_wird_mit_faelligkeit_und_erinnerung_angelegt(werkzeuge):
    abschluss = _chat_direkt("Erinnere mich morgen um 9 Uhr an den Anruf bei Oma", werkzeuge)
    assert abschluss["status"] == "completed"
    assert abschluss["answer"].endswith(
        "– fällig 09.12.2026 09:00, Erinnerung 2026-12-09 09:00 (solange DLive geöffnet ist)")
    todo = ToDoService().get_all_todos(status="aktiv")[0]
    assert (todo.titel, todo.datum, todo.uhrzeit, todo.erinnerung) == ("Anruf bei Oma", MORGEN, "09:00", f"{MORGEN} 09:00")


def test_ablauf_termin_mit_uhrzeit_und_notiz(werkzeuge):
    termin = _chat_direkt("Lege einen Termin Zahnarzt am Freitag um 10 Uhr an", werkzeuge)
    assert termin["status"] == "completed" and "um 10:00" in termin["answer"]
    gespeichert = [e for _, e in werkzeuge.calendar_manager.alle_events_roh()]
    assert [(e["titel"], e["datum"], e["startzeit"]) for e in gespeichert] == [("Zahnarzt", FREITAG, "10:00")]
    notiz = _chat_direkt("Notiere: Milch kaufen", werkzeuge)
    assert notiz["status"] == "completed" and notiz["answer"] == "Notiz „Milch kaufen“ angelegt (12 Zeichen)."
    assert [(n.titel, n.inhalt) for n in NoteService().get_all_notes()] == [("Milch kaufen", "Milch kaufen")]
    assert date.fromisoformat(FREITAG).weekday() == 4
