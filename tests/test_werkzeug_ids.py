"""E20 P1 – ID-Lücke zwischen Such- und Aktionswerkzeugen (J11, J12, B5), 30.11.2026.

Vorher: ``search_notes`` und ``search_todos`` nannten nur Titel, ``read_note``/``complete_todo`` verlangen die ID –
im echten Betrieb konnte Jarvis keine Notiz lesen (0 von 32 Leseversuchen, Live 21./22.11.) und kein ToDo erledigen
(``complete_todo`` wurde zudem nie angeboten). Die Suche verglich den ganzen Begriff als Teilstring.

Nachweisarten: Logik (Suche, Formate, Routing, Klassifikation) · echte Werkzeuge auf der Wegwerf-Datenbank
(``conftest.py``) · Abläufe durch den echten Jarvis-Chat-Pfad mit echten Werkzeugen und einem ATTRAPPEN-Modell.
"""
from __future__ import annotations

import queue
import threading
from types import SimpleNamespace

import pytest

from src.application.services.coding_agent_session import CodingAgentSession
from src.application.services.note_service import NoteDTO, NoteService
from src.application.services.suche import (
    TEILWEISE_HOECHSTENS,
    id_aus_angabe,
    nur_teilweise,
    suchwoerter,
    trefferzeilen,
    wortweise_suchen,
)
from src.application.services.todo_service import ToDoDTO, ToDoService
from src.infrastructure.ai.agentensteuerung import KORREKTUR_AKTION_AUSSTEHEND
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp, klassifiziere
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.quellenbindung import Quellenbuch, suchtreffer
from src.infrastructure.database.repository import DatabaseManager


@pytest.fixture(autouse=True)
def datenordner(tmp_path, monkeypatch):
    """Jeder Test mit eigener, leerer Wegwerf-Datenbank (Muster aus test_notizen)."""
    import config.settings as settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    yield tmp_path
    DatabaseManager.reset()


# ------------------------------------------------------------------ Hilfen (wie in test_quellenbindung)
def _chat(frage, runtime, executor):
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.runtime = runtime
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}
    session.pending_direct_action = None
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


def _echter_executor(frage, aufgerufen=None):
    werkzeuge = DLiveInternalTools()

    def executor(name, argumente):
        if aufgerufen is not None:
            aufgerufen.append(name)
        return werkzeuge.execute_result(name, argumente, user_request=frage)
    executor.tool_schemas = werkzeuge.tool_schemas_for_request(frage)
    executor.direct_intent = None
    return executor


def _namen(frage):
    return sorted(s["function"]["name"] for s in DLiveInternalTools().tool_schemas_for_request(frage))


# ================================================================== Logik: wortweise Suche
def test_suchwoerter_ohne_fuell_und_gattungswoerter_ohne_dubletten():
    assert suchwoerter("Mitschrift zur Industrialisierung") == ["industrialisierung"]
    assert suchwoerter("Mathe OR Physik") == ["mathe", "physik"]
    assert suchwoerter("Was steht in meiner Notiz über den Weberaufstand 1844?") == ["weberaufstand", "1844"]
    assert suchwoerter("Kapitel 3 Kapitel") == ["kapitel", "3"]          # einzelne Ziffer bleibt, Dublette nicht
    assert suchwoerter("Notizen") == [] and suchwoerter("") == [] and suchwoerter(None) == []


def _obj(titel, text=""):
    return SimpleNamespace(titel=titel, text=text)


def _suche(objekte, begriff):
    treffer, teilweise = wortweise_suchen(objekte, begriff, titel=lambda o: o.titel, text=lambda o: o.text)
    return [t.objekt.titel for t in treffer], teilweise


def test_wortweise_suche_reihenfolge_egal_teilwort_genuegt_titel_zuerst():
    objekte = [_obj("Wiederholung", "Industrialisierung in England, Mitschrift"), _obj("Mitschrift Industrialisierung"),
               _obj("Geheimplan"), _obj("Mathe/Physik Formelsammlung")]
    assert _suche(objekte, "Industrialisierung Mitschrift") == (["Mitschrift Industrialisierung", "Wiederholung"], False)
    assert _suche(objekte, "Mitschrift zur Industrialisierung") == (["Mitschrift Industrialisierung", "Wiederholung"], False)
    assert _suche(objekte, "Geheim") == (["Geheimplan"], False)
    assert _suche(objekte, "Mathe OR Physik") == (["Mathe/Physik Formelsammlung"], False)


def test_wortweise_suche_teilweise_nur_ab_der_haelfte_der_woerter_und_begrenzt():
    objekte = [_obj("Industrialisierung"), _obj("England Reise"), _obj("Sonstiges")]
    assert _suche(objekte, "Industrialisierung England") == (["Industrialisierung", "England Reise"], True)
    assert _suche(objekte, "Industrialisierung Weberaufstand Schlesien") == ([], False)   # 1 von 3 < Hälfte
    viele = [_obj(f"Mathe {i}") for i in range(TEILWEISE_HOECHSTENS + 3)]
    titel, teilweise = _suche(viele, "Mathe Physik")
    assert teilweise and len(titel) == TEILWEISE_HOECHSTENS


def test_wortweise_suche_zahlen_nur_ganz_ohne_suchwort_teilstring_leer_alles():
    objekte = [_obj("Kapitel 12"), _obj("Kapitel 1"), _obj("Notizen zum Projekt")]
    assert _suche(objekte, "Kapitel 1") == (["Kapitel 1"], False)
    assert _suche(objekte, "Notizen") == (["Notizen zum Projekt"], False)           # alter Teilstring-Vergleich
    assert _suche(objekte, "")[0] == ["Kapitel 12", "Kapitel 1", "Notizen zum Projekt"]


def test_trefferzeilen_teilweise_und_id_angaben():
    text = "Found notes (2):\n- id=ab12 title=Mitschrift Industrialisierung\n- id=cd34 title=Bio/Chemie\nUse read_note …"
    assert trefferzeilen(text) == [("ab12", "Mitschrift Industrialisierung"), ("cd34", "Bio/Chemie")]
    assert trefferzeilen("- id=t1 title=Bio lernen status=aktiv due=2026-12-01 18:00") == [("t1", "Bio lernen")]
    assert trefferzeilen("Found notes: A, B") == [] and trefferzeilen(None) == []
    assert nur_teilweise("Found notes (partial match: 1 of 2 search words; no entry contains all words):\n- id=x title=y")
    assert not nur_teilweise(text)
    assert id_aus_angabe("ab12") == "ab12" and id_aus_angabe(" id=ab12 title=Mitschrift") == "ab12"
    assert id_aus_angabe("note_id: „ab12“") == "ab12" and id_aus_angabe("„Formelsammlung“") == "Formelsammlung"


# ================================================================== echte Werkzeuge: Notizen (Wegwerf-DB)
def test_notizsuche_nennt_ids_findet_wortweise_ohne_papierkorb_mit_archiv():
    service = NoteService()
    a = service.add_note(NoteDTO(titel="Mitschrift Industrialisierung", inhalt="Weberaufstand 1844"))
    b = service.add_note(NoteDTO(titel="Mathe/Physik Formelsammlung", inhalt="F = m·a", archiviert=True))
    c = service.add_note(NoteDTO(titel="Alte Industrialisierung", inhalt="Papierkorb"))
    service.in_papierkorb(c)
    werkzeuge = DLiveInternalTools()

    ergebnis = werkzeuge.tool_search_notes("Mitschrift zur Industrialisierung")
    assert ergebnis.startswith("Found notes (1):\n") and f"- id={a} title=Mitschrift Industrialisierung" in ergebnis
    assert c not in ergebnis and "read_note" in ergebnis
    assert trefferzeilen(werkzeuge.tool_search_notes("Mathe OR Physik")) == [(b, "Mathe/Physik Formelsammlung")]
    assert werkzeuge.tool_search_notes("Biologie") == "No matching notes found."
    assert [n.id for n in service.search_notes("industrialisierung weberaufstand")] == [a]


def test_notizsuche_kennzeichnet_teilweise_treffer_und_begrenzt_lange_listen():
    service = NoteService()
    a = service.add_note(NoteDTO(titel="Industrialisierung", inhalt="Weberaufstand"))
    werkzeuge = DLiveInternalTools()
    teilweise = werkzeuge.tool_search_notes("Industrialisierung England")
    assert teilweise.startswith("Found notes (partial match: 1 of 2 search words") and f"- id={a} " in teilweise
    assert "Check that it is the note the user meant." in teilweise
    assert service.search_notes("Industrialisierung England") == []          # Dienst: nur vollständige Treffer
    for i in range(23):
        service.add_note(NoteDTO(titel=f"Vokabeln Liste {i}", inhalt=""))
    viele = werkzeuge.tool_search_notes("Vokabeln")
    assert viele.startswith("Found notes (23):") and len(trefferzeilen(viele)) == 20
    assert "... and 3 more; use more specific search words." in viele


def test_read_note_mit_id_auch_als_ergebniszeile_aber_nicht_aus_dem_papierkorb():
    service = NoteService()
    a = service.add_note(NoteDTO(titel="Formeln", inhalt="E = mc²"))
    b = service.add_note(NoteDTO(titel="Gelöscht", inhalt="weg"))
    service.in_papierkorb(b)
    werkzeuge = DLiveInternalTools()
    assert werkzeuge.execute_result("read_note", {"note_id": a})["result"] == "E = mc²"
    assert werkzeuge.execute_result("read_note", {"note_id": f"id={a} title=Formeln"})["result"] == "E = mc²"
    for kennung in (b, "Gelöscht", "n-999"):
        fehler = werkzeuge.execute_result("read_note", {"note_id": kennung})
        assert fehler["success"] is False and fehler["error"]["type"] == "NOT_FOUND"
        assert b not in fehler["error"]["message"] or kennung == b          # nie ein Kandidat aus dem Papierkorb
    teil = werkzeuge.execute_result("read_note", {"note_id": "Formel"})     # Teil eines Titels: Kandidaten mit ID
    assert teil["success"] is False and f"possible matches: id={a} title=Formeln" in teil["error"]["message"]


# ================================================================== echte Werkzeuge: ToDos (Wegwerf-DB)
def _todo(titel, **felder):
    return ToDoService().add_todo(ToDoDTO(titel=titel, **felder))


def test_todosuche_nennt_id_status_und_faelligkeit_und_sucht_wortweise():
    bio = _todo("Bio lernen", beschreibung="Kapitel Zellbiologie", datum="2026-12-01", uhrzeit="18:00")
    ref = _todo("Referat Geschichte", status="erledigt")
    ergebnis = DLiveInternalTools().tool_search_todos("Zellbiologie Bio")
    assert ergebnis.startswith("Found ToDos (1):\n")
    assert f"- id={bio} title=Bio lernen status=aktiv due=2026-12-01 18:00" in ergebnis
    assert f"- id={ref} title=Referat Geschichte status=erledigt" in DLiveInternalTools().tool_search_todos("Referat")
    assert DLiveInternalTools().tool_search_todos("Mathe") == "No matching ToDos found."


def test_complete_todo_per_id_auch_als_ergebniszeile_bereits_erledigt_und_unbekannt():
    bio = _todo("Bio lernen")
    werkzeuge = DLiveInternalTools()
    erledigt = werkzeuge.execute_result("complete_todo", {"todo_id": f"id={bio} title=Bio lernen status=aktiv"})
    assert erledigt["success"] is True
    assert erledigt["result"] == {"id": bio, "titel": "Bio lernen", "status": "erledigt", "bereits_erledigt": False}
    assert [t.id for t in ToDoService().get_all_todos(status="erledigt")] == [bio]
    nochmal = werkzeuge.execute_result("complete_todo", {"todo_id": bio})
    assert nochmal["success"] is True and nochmal["result"]["bereits_erledigt"] is True
    fehler = werkzeuge.execute_result("complete_todo", {"todo_id": "n-999"})
    assert fehler["success"] is False and fehler["error"]["type"] == "NOT_FOUND"


def test_complete_todo_mit_titel_nur_bei_genau_einem_aktiven_todo_mit_genau_diesem_titel():
    """Live 30.11.: qwen2.5:7b und llama3.2 übergaben den Titel statt der ID. Beim Schreiben gilt nur ein exakt gleicher,
    eindeutiger Titel eines AKTIVEN ToDos – Teilübereinstimmungen werden nie erledigt, aber mit ID als Kandidat genannt."""
    bio = _todo("Bio lernen")
    _todo("Referat Geschichte vorbereiten")
    erstes, zweites = _todo("Doppelt"), _todo("doppelt ")
    werkzeuge = DLiveInternalTools()
    assert werkzeuge.execute_result("complete_todo", {"todo_id": "„Bio lernen“"})["result"]["id"] == bio
    teil = werkzeuge.execute_result("complete_todo", {"todo_id": "Referat Geschichte"})
    assert teil["success"] is False and "possible matches: id=" in teil["error"]["message"]
    assert "title=Referat Geschichte vorbereiten" in teil["error"]["message"]
    doppelt = werkzeuge.execute_result("complete_todo", {"todo_id": "Doppelt"})
    assert doppelt["success"] is False and "several ToDos have this title" in doppelt["error"]["message"]
    assert erstes in doppelt["error"]["message"] and zweites in doppelt["error"]["message"]
    keins = werkzeuge.execute_result("complete_todo", {"todo_id": "Steuererklärung"})
    assert keins["success"] is False and "tell the user instead of guessing ids" in keins["error"]["message"]
    assert sorted(t.titel for t in ToDoService().get_all_todos(status="aktiv")) == [
        "Doppelt", "Referat Geschichte vorbereiten", "doppelt "]


# ================================================================== Routing und Klassifikation
@pytest.mark.parametrize("frage", [
    "Markiere mein ToDo Bio lernen als erledigt",
    "Hake das ToDo Einkaufen ab",
    "Setze das ToDo Referat auf erledigt",
    "Erledige das ToDo Referat",
    "Mark my todo Einkaufen as done",
])
def test_todo_erledigen_bekommt_suche_und_complete_todo(frage):
    assert _namen(frage) == ["complete_todo", "search_todos"]


@pytest.mark.parametrize("frage, erwartet", [
    ("Markiere das ToDo Bio nicht als erledigt", []),
    ("Erstelle ein ToDo: Steuererklärung als erledigt abheften", ["create_todo"]),
    ("Erstelle ein ToDo Bio lernen", ["create_todo"]),
    ("Ich muss das ToDo noch erledigen", []),
    # E26 Paket 1 (J13): Übersicht → nur lesende Listen-/Suchwerkzeuge, weiterhin kein complete_todo (vorher: [])
    ("Zeig mir meine erledigten ToDos", ["list_todos", "search_todos"]),
    ("Suche mein ToDo Bio", ["search_todos"]),
])
def test_kein_complete_todo_ohne_ausdrueckliche_aufforderung(frage, erwartet):
    assert _namen(frage) == erwartet


def test_abhaken_ist_eine_dlive_aktion():
    assert klassifiziere("Hake das ToDo Einkaufen ab").typ is Aufgabentyp.APP_AKTION
    assert klassifiziere("Das ToDo Einkaufen bitte abhaken").typ is Aufgabentyp.APP_AKTION


# ================================================================== Quellenbindung: neues Format, Titel (B5)
def test_quellenbuch_liest_trefferzeilen_und_nennt_den_titel_der_gelesenen_notiz():
    buch = Quellenbuch()
    gefunden = {"success": True, "status": "success",
                "result": "Found notes (1):\n- id=ab12 title=Mitschrift Industrialisierung\nUse read_note …"}
    buch.erfasse("search_notes", {"query": "Industrialisierung"}, gefunden)
    buch.erfasse("read_note", {"note_id": "id=ab12"}, {"success": True, "status": "success", "result": "Text"})
    assert buch.zeilen() == ["Notizsuche „Industrialisierung“: gefunden – Mitschrift Industrialisierung",
                             "Notiz „Mitschrift Industrialisierung“ gelesen (4 Zeichen)"]
    assert buch.quellenzeile().startswith("Quelle: Notiz „Mitschrift Industrialisierung“ gelesen.")
    gelesen = buch.beleg(klassifiziere("Was steht in meiner Notiz zur Industrialisierung?").notizabsicht)["gelesene_notizen"]
    assert gelesen[0]["note_id"] == "ab12" and gelesen[0]["titel"] == "Mitschrift Industrialisierung"


def test_suchtreffer_erkennt_neues_und_altes_format():
    assert suchtreffer("Found notes (1):\n- id=a title=X") is True
    assert suchtreffer("Found notes (partial match: 1 of 2 search words; no entry contains all words):\n- id=a title=X")
    assert suchtreffer("Found notes (1):") is None                 # Kopf ohne Zeilen: Format unbekannt
    assert suchtreffer("Found notes: A, B") is True and suchtreffer("No matching notes found.") is False
    buch = Quellenbuch()
    buch.erfasse("search_notes", {"query": "x y"}, {"success": True, "status": "success", "result":
                 "Found notes (partial match: 1 of 2 search words; no entry contains all words):\n- id=a title=X"})
    assert buch.zeilen() == ["Notizsuche „x y“: nur teilweise passende Treffer – X"]


# ================================================================== Abläufe: echter Chat-Pfad, echte Werkzeuge, ATTRAPPEN-Modell
def test_ablauf_todo_erledigen_suche_dann_complete_todo():
    bio = _todo("Bio lernen")
    frage = "Hake das ToDo Bio lernen ab"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Bio lernen"}, 1)]),
        _antwort(calls=[_aufruf("complete_todo", {"todo_id": bio}, 2)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _echter_executor(frage))
    assert abschluss["status"] == "completed" and abschluss["answer"] == "ToDo als erledigt markiert: „Bio lernen“."
    assert [t.id for t in ToDoService().get_all_todos(status="erledigt")] == [bio]
    assert len(runtime.anfragen) == 2                     # nach dem bestätigten Schreiben kein weiterer Modellaufruf


def test_ablauf_nur_gesucht_ist_nicht_erledigt_eine_korrektur_dann_failed():
    bio = _todo("Bio lernen")
    frage = "Hake das ToDo Bio lernen ab"
    aufgerufen = []
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Bio lernen"}, 1)]),
        _antwort("Ich habe dein ToDo „Bio lernen“ gefunden."),
    )
    abschluss = _chat(frage, runtime, _echter_executor(frage, aufgerufen))
    assert abschluss["status"] == "failed"
    assert abschluss["errors"][0]["type"] == "ACTION_NOT_EXECUTED"
    assert "Die verlangte Aktion wurde nicht ausgeführt" in abschluss["answer"]
    assert sum(1 for a in runtime.anfragen if a["question"] == KORREKTUR_AKTION_AUSSTEHEND) == 1
    assert aufgerufen == ["search_todos"] and ToDoService().get_all_todos(status="aktiv")[0].id == bio


def test_ablauf_korrekturrunde_fuehrt_zum_erledigen_auch_bei_mehrstufig():
    bio = _todo("Bio lernen")
    frage = "Markiere mein ToDo Bio lernen als erledigt"
    # E26 Paket 2 (bewusst geändert): vorher MEHRSTUFIG, weil „lernen“ im TITEL als weitere Leistung zählte. Bearbeitungen
    # vorhandener Einträge werden jetzt vor „mehrstufig“ erkannt; der Ablauf unten (Korrekturrunde → erledigt) bleibt gleich.
    assert klassifiziere(frage).typ is Aufgabentyp.APP_AKTION
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Bio"}, 1)]),
        _antwort("Gefunden: Bio lernen."),
        _antwort(calls=[_aufruf("complete_todo", {"todo_id": f"id={bio}"}, 2)]),
    )
    abschluss = _chat(frage, runtime, _echter_executor(frage))
    assert abschluss["status"] == "completed" and "„Bio lernen“" in abschluss["answer"]
    assert runtime.anfragen[2]["question"] == KORREKTUR_AKTION_AUSSTEHEND
    assert ToDoService().get_all_todos(status="aktiv") == []


def test_ablauf_unbekanntes_todo_kein_erfolg_und_keine_aenderung():
    _todo("Bio lernen")
    frage = "Hake das ToDo Chemie ab"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Chemie"}, 1)]),
        _antwort("Ich habe kein ToDo „Chemie“ gefunden."),
    )
    abschluss = _chat(frage, runtime, _echter_executor(frage))
    assert abschluss["status"] == "failed" and "kein ToDo „Chemie“ gefunden" in abschluss["answer"]
    assert len(ToDoService().get_all_todos(status="aktiv")) == 1
