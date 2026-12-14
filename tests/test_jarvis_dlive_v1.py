"""E26 Paket 1 – Jarvis kann DLive lesen und bearbeiten (08.12.2026).

Vorher: „Welche ToDos habe ich?“ und „Welche Termine habe ich morgen?“ liefen als Wissensfrage ohne Werkzeug (das Modell
hatte keine Daten), ein ToDo ließ sich nicht ändern und „Füge meiner Notiz … hinzu“ legte eine NEUE Notiz an.
Jetzt: list_todos, list_appointments, update_todo, append_to_note; Routing und Klassifikation nutzen dieselbe Erkennung
(dlive_absicht); Übersichten und Bestätigungen kommen als fester DLive-Text (kein Modelltext über die Daten).

Nachweisarten: Logik (Erkennung, Routing, Klassifikation) · echte Werkzeuge auf Wegwerf-Datenbank und Wegwerf-Kalender ·
Abläufe durch den echten Jarvis-Chat-Pfad mit echten Werkzeugen und einem ATTRAPPEN-Modell (kein Live-Modell).
"""
from __future__ import annotations

import queue
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest

from Kalender.kalender_manager import KalenderManager
from Kalender.kalender_utils import (
    berlin_heute,
    datum_aus_natuerlicher_angabe,
    wochentag_fuer_datum,
)
from src.application.services.coding_agent_session import CodingAgentSession
from src.application.services.note_service import NoteDTO, NoteService
from src.application.services.todo_service import ToDoDTO, ToDoService
from src.infrastructure.ai import dlive_absicht
from src.infrastructure.ai.agentensteuerung import (
    KORREKTUR_AKTION_AUSSTEHEND,
    SCHREIBWERKZEUGE,
)
from src.infrastructure.ai.aufgaben_klassifikation import (
    Aufgabentyp,
    klassifiziere,
    notizabsicht,
    teilaufgaben_erkennen,
)
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.tool_registry import _DLIVE_RISIKEN, Risiko
from src.infrastructure.database.repository import DatabaseManager


@pytest.fixture(autouse=True)
def datenordner(tmp_path, monkeypatch):
    """Jeder Test mit eigener, leerer Wegwerf-Datenbank."""
    from config import settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    yield tmp_path
    DatabaseManager.reset()


@pytest.fixture
def werkzeuge(tmp_path):
    """Echte Werkzeuge; Kalender, Hobby- und Lernplanordner je Test als Wegwerfordner."""
    tools = DLiveInternalTools()
    tools.calendar_manager = KalenderManager(
        kalender_ordner=tmp_path / "kalender", todo_ordner=tmp_path / "todos", hobby_ordner=tmp_path / "hobby",
        lernplan_ordner=tmp_path / "lernplan", todo_service=tools.todo_service,
    )
    return tools


# ------------------------------------------------------------------ Hilfen (wie in test_werkzeug_ids)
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


def _executor(frage, tools, aufgerufen=None):
    def executor(name, argumente):
        if aufgerufen is not None:
            aufgerufen.append(name)
        return tools.execute_result(name, argumente, user_request=frage)
    executor.tool_schemas = tools.tool_schemas_for_request(frage)
    executor.direct_intent = None
    return executor


def _namen(frage):
    return sorted(s["function"]["name"] for s in DLiveInternalTools().tool_schemas_for_request(frage))


def _todo(titel, **felder):
    return ToDoService().add_todo(ToDoDTO(titel=titel, **felder))


def _notiz(titel, inhalt=""):
    return NoteService().add_note(NoteDTO(titel=titel, inhalt=inhalt))


def _tag(angabe):
    return datum_aus_natuerlicher_angabe(angabe, heute=berlin_heute(), allow_bare_weekday=True)


# ================================================================== Logik: Erkennung, Routing, Klassifikation
@pytest.mark.parametrize("frage, erwartet", [
    ("Welche ToDos habe ich?", ["list_todos", "search_todos"]),
    ("Zeig mir meine erledigten ToDos", ["list_todos", "search_todos"]),
    ("Welche ToDos sind noch nicht erledigt?", ["list_todos", "search_todos"]),
    ("Welche ToDos muss ich noch machen?", ["list_todos", "search_todos"]),
    ("Welche ToDos haben hohe Priorität?", ["list_todos", "search_todos"]),
    ("Welche Termine habe ich morgen?", ["list_appointments"]),
    ("Was steht morgen an?", ["list_appointments"]),
    ("Was habe ich am Freitag vor?", ["list_appointments"]),
    ("Habe ich diese Woche Termine?", ["list_appointments"]),
    ("Welche ToDos und Termine habe ich morgen?", ["list_appointments", "list_todos", "search_todos"]),
])
def test_uebersichtsfragen_bekommen_listenwerkzeuge_und_gelten_als_abfrage(frage, erwartet):
    assert _namen(frage) == erwartet
    profil = klassifiziere(frage)
    assert profil.typ is Aufgabentyp.APP_ABFRAGE and profil.braucht_werkzeuge and not profil.direkt_beantworten


@pytest.mark.parametrize("frage", [
    "Was ist ein Termin?", "Was bedeutet ToDo?", "Was steht an der Tafel?", "Zeig mir keine Termine",
])
def test_keine_abfrage_ohne_bezug_auf_eigene_eintraege(frage):
    assert _namen(frage) == []
    assert klassifiziere(frage).typ is not Aufgabentyp.APP_ABFRAGE


@pytest.mark.parametrize("frage, erwartet", [
    ("Verschiebe das ToDo Einkaufen auf Freitag", ["search_todos", "update_todo"]),
    ("Ändere das Datum des ToDos Einkaufen auf morgen", ["search_todos", "update_todo"]),
    ("Benenne das ToDo Einkaufen in Wocheneinkauf um", ["search_todos", "update_todo"]),
    ("Setze die Priorität vom ToDo Einkaufen auf hoch", ["search_todos", "update_todo"]),
    ("Füge meiner Notiz Einkauf hinzu: Milch und Eier", ["append_to_note", "search_notes"]),
    ("Ergänze meine Notiz Mathe um: Termin nicht vergessen", ["append_to_note", "search_notes"]),
])
def test_bearbeitungen_bekommen_suche_und_schreibwerkzeug(frage, erwartet):
    assert _namen(frage) == erwartet
    assert klassifiziere(frage).typ in {Aufgabentyp.APP_AKTION, Aufgabentyp.MEHRSTUFIG}


def test_anhaengen_entscheidet_nur_der_auftragsteil():
    # Der angehängte Text („zeigt“, „nicht“, „Termin“) darf weder Lesewerkzeuge noch die Verneinungssperre auslösen.
    frage = "Ergänze meine Notiz Mathe um: Die Ableitung zeigt die Steigung, nicht vergessen"
    assert notizabsicht(frage) is None
    assert _namen(frage) == ["append_to_note", "search_notes"]
    assert klassifiziere(frage).typ is Aufgabentyp.APP_AKTION
    assert not dlive_absicht.notiz_anhaengen(dlive_absicht.normalisieren("Erstelle eine neue Notiz und füge sie hinzu"))
    assert not dlive_absicht.notiz_anhaengen(dlive_absicht.normalisieren("Füge meiner Notiz nichts hinzu"))


def test_bearbeitungen_umgehen_den_direkten_anlegepfad():
    # Vorher legte der Direktpfad bei „füge … hinzu“ + „ToDo“ sofort ein NEUES ToDo an.
    anhaengen = "Füge meiner Notiz Einkauf hinzu: ToDo-Liste prüfen"
    beschreibung = "Füge dem ToDo Einkaufen die Beschreibung Milch hinzu"
    assert DLiveInternalTools.direct_action_for_request(anhaengen) is None
    assert DLiveInternalTools.direct_action_for_request(beschreibung) is None
    assert _namen(anhaengen) == ["append_to_note", "search_notes"]
    assert _namen(beschreibung) == ["search_todos", "update_todo"]
    assert DLiveInternalTools.direct_action_for_request("Erstelle ein ToDo: Einkaufen")["kind"] == "execute"


@pytest.mark.parametrize("frage, erwartet, typ", [
    ("Hake das ToDo Einkaufen ab", ["complete_todo", "search_todos"], Aufgabentyp.APP_AKTION),
    ("Erstelle ein ToDo Einkaufen", ["create_todo"], Aufgabentyp.APP_AKTION),
    ("Lege morgen einen Termin Zahnarzt an", ["create_calendar_event"], Aufgabentyp.APP_AKTION),
    ("Was steht in meiner Notiz zur Industrialisierung?", ["read_note", "search_notes"], Aufgabentyp.DATEI_ANALYSE),
    ("Welche Notizen habe ich zu Mathe?", ["read_note", "search_notes"], Aufgabentyp.DATEISUCHE),
    ("Markiere das ToDo Bio nicht als erledigt", [], None),
])
def test_bisherige_entscheidungen_bleiben(frage, erwartet, typ):
    assert _namen(frage) == erwartet
    if typ is not None:
        assert klassifiziere(frage).typ is typ


def test_code_auftraege_bleiben_projektarbeit():
    profil = klassifiziere("Ändere in todo_service.py die Funktion update_todo, damit sie das Datum prüft")
    assert profil.typ is Aufgabentyp.PROJEKTAENDERUNG


def test_formatvorgaben_sind_keine_teilaufgaben():
    # P2.2-Probe 08.12.: „mir in höchstens 8 Sätzen“ wurde als eigener Teil gezählt → Antwort galt als unvollständig.
    assert teilaufgaben_erkennen("Erkläre mir in höchstens 8 Sätzen, wie die Photosynthese funktioniert.") == ()
    assert teilaufgaben_erkennen("Erkläre mir in höchstens 8 Sätzen, was Inflation ist.") == ()
    assert teilaufgaben_erkennen("Erkläre kurz, einfach und mit Beispielen die Inflation.") == ()
    assert teilaufgaben_erkennen("Behandle die Ursachen, den Verlauf und die Folgen.") == (
        "die Ursachen", "den Verlauf", "die Folgen")


def test_neue_werkzeuge_sind_eingestuft():
    assert _DLIVE_RISIKEN["list_todos"][0] is Risiko.LESEN and _DLIVE_RISIKEN["list_appointments"][0] is Risiko.LESEN
    assert _DLIVE_RISIKEN["update_todo"][0] is Risiko.SCHREIBEN and _DLIVE_RISIKEN["append_to_note"][0] is Risiko.SCHREIBEN
    assert {"update_todo", "append_to_note"} <= SCHREIBWERKZEUGE
    assert {"list_todos", "list_appointments"}.isdisjoint(SCHREIBWERKZEUGE)


# ================================================================== Echte Werkzeuge (Wegwerfdaten)
def test_list_todos_filtert_und_liefert_festen_text(werkzeuge):
    morgen, in_zehn_tagen = berlin_heute() + timedelta(days=1), berlin_heute() + timedelta(days=10)
    _todo("Bio lernen", datum=morgen.isoformat(), uhrzeit="18:00", prioritaet="Hoch")
    _todo("Wäsche", datum=in_zehn_tagen.isoformat(), prioritaet="Mittel")
    fertig = _todo("Altes ToDo")
    ToDoService().set_status(fertig, "erledigt")

    aktiv = werkzeuge.tool_list_todos()
    assert aktiv["anzahl"] == 2 and [e["titel"] for e in aktiv["eintraege"]] == ["Bio lernen", "Wäsche"]
    zeilen = aktiv["text"].splitlines()
    assert zeilen[0] == "Offene ToDos (2):"
    assert zeilen[1].startswith("- Bio lernen – fällig ") and zeilen[1].endswith(f"{morgen.strftime('%d.%m.%Y')} 18:00 – Priorität Hoch")
    assert "Priorität" not in zeilen[2]                         # „Mittel“ ist die Vorgabe und wird nicht genannt
    bis_morgen = werkzeuge.tool_list_todos(bis_datum="morgen")
    assert [e["titel"] for e in bis_morgen["eintraege"]] == ["Bio lernen"]
    assert bis_morgen["text"].startswith(f"Offene ToDos fällig bis {morgen.strftime('%d.%m.%Y')} (1):")
    assert [e["titel"] for e in werkzeuge.tool_list_todos(status="erledigt")["eintraege"]] == ["Altes ToDo"]
    assert werkzeuge.tool_list_todos(status="alle")["anzahl"] == 3


def test_list_todos_leer_und_ungueltige_angaben(werkzeuge):
    assert werkzeuge.tool_list_todos()["text"] == "Offene ToDos: keine."
    fehler = werkzeuge.execute_result("list_todos", {"status": "irgendwas"})
    assert fehler["success"] is False
    assert werkzeuge.execute_result("list_todos", {"bis_datum": "irgendwann"})["success"] is False


def test_update_todo_aendert_nur_genannte_felder_und_prueft(werkzeuge):
    todo_id = _todo("Einkaufen", beschreibung="Milch", prioritaet="Mittel", kategorie="Privat")
    ergebnis = werkzeuge.execute_result("update_todo", {"todo_id": f"id={todo_id}", "datum": "Freitag", "prioritaet": "hoch"})
    assert ergebnis["success"] is True
    freitag = _tag("Freitag")
    gespeichert = next(t for t in ToDoService().get_all_todos(status="aktiv") if t.id == todo_id)
    assert (gespeichert.datum, gespeichert.prioritaet) == (freitag.isoformat(), "Hoch")
    assert (gespeichert.titel, gespeichert.beschreibung, gespeichert.kategorie) == ("Einkaufen", "Milch", "Privat")
    assert ergebnis["result"]["text"] == (
        f"ToDo „Einkaufen“ geändert: fällig {wochentag_fuer_datum(freitag)}, {freitag.strftime('%d.%m.%Y')}, Priorität Hoch.")


def test_update_todo_titel_statt_id_und_ehrliche_fehler(werkzeuge):
    todo_id = _todo("Einkaufen")
    umbenannt = werkzeuge.execute_result("update_todo", {"todo_id": "Einkaufen", "titel": "Wocheneinkauf"})
    assert umbenannt["success"] is True and umbenannt["result"]["vorher_titel"] == "Einkaufen"
    assert ToDoService().get_all_todos(status="aktiv")[0].titel == "Wocheneinkauf"
    assert umbenannt["result"]["text"] == "ToDo „Einkaufen“ geändert: neuer Titel „Wocheneinkauf“."
    unbekannt = werkzeuge.execute_result("update_todo", {"todo_id": "Chemie", "datum": "morgen"})
    assert unbekannt["success"] is False and "was not found" in unbekannt["error"]["message"]
    ohne_feld = werkzeuge.execute_result("update_todo", {"todo_id": todo_id})
    assert ohne_feld["success"] is False
    falsche_stufe = werkzeuge.execute_result("update_todo", {"todo_id": todo_id, "prioritaet": "sehr sehr wichtig"})
    assert falsche_stufe["success"] is False
    assert ToDoService().get_all_todos(status="aktiv")[0].prioritaet == ""     # nichts geschrieben


def test_append_to_note_haengt_an_und_ueberschreibt_nie(werkzeuge):
    note_id = _notiz("Einkauf", "Brot")
    ergebnis = werkzeuge.execute_result("append_to_note", {"note_id": f"id={note_id}", "text": "Milch und Eier"})
    assert ergebnis["success"] is True
    assert NoteService().get_note(note_id).inhalt == "Brot\n\nMilch und Eier"
    assert ergebnis["result"]["text"] == "An die Notiz „Einkauf“ angehängt (14 Zeichen): „Milch und Eier“"
    per_titel = werkzeuge.execute_result("append_to_note", {"note_id": "Einkauf", "text": "Käse"})
    assert per_titel["success"] is True and NoteService().get_note(note_id).inhalt.endswith("\n\nKäse")
    leer = werkzeuge.execute_result("append_to_note", {"note_id": note_id, "text": "   "})
    unbekannt = werkzeuge.execute_result("append_to_note", {"note_id": "Gibt es nicht", "text": "x"})
    assert leer["success"] is False and unbekannt["success"] is False
    assert NoteService().get_note(note_id).inhalt == "Brot\n\nMilch und Eier\n\nKäse"


def test_list_appointments_zeitraum_mit_terminen_und_faelligen_todos(werkzeuge):
    morgen = berlin_heute() + timedelta(days=1)
    werkzeuge.calendar_manager.event_speichern({
        "titel": "Zahnarzt", "datum": morgen.isoformat(), "startzeit": "09:30", "kategorie": "Termine",
        "wiederholung": {"typ": "keine"},
    })
    _todo("Referat abgeben", datum=morgen.isoformat())
    ergebnis = werkzeuge.tool_list_appointments("morgen")
    assert ergebnis["von"] == ergebnis["bis"] == morgen.isoformat() and ergebnis["anzahl"] == 2
    zeilen = ergebnis["text"].splitlines()
    assert zeilen[0] == f"Termine {morgen.strftime('%d.%m.%Y')}:"
    assert zeilen[2:] == ["- 09:30 Zahnarzt", "- Referat abgeben (ToDo)"]
    leer = werkzeuge.tool_list_appointments("heute")
    assert leer["anzahl"] == 0 and leer["text"] == f"Termine {berlin_heute().strftime('%d.%m.%Y')}: keine Einträge."
    assert werkzeuge.execute_result("list_appointments", {"von": "heute", "bis": "gestern"})["success"] is False
    zu_lang = (berlin_heute() + timedelta(days=70)).isoformat()
    assert werkzeuge.execute_result("list_appointments", {"von": "heute", "bis": zu_lang})["success"] is False


# ================================================================== Abläufe: echter Chat-Pfad, echte Werkzeuge, ATTRAPPE
def test_ablauf_todo_uebersicht_ist_feste_dlive_antwort(werkzeuge):
    _todo("Bio lernen")
    frage = "Welche ToDos habe ich?"
    runtime = Skript(_antwort(calls=[_aufruf("list_todos", {"status": "aktiv"})]), _antwort("Erfundenes ToDo: Steuer"))
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed"
    assert abschluss["answer"] == "Offene ToDos (1):\n- Bio lernen"
    assert abschluss["aufgabe"]["typ"] == "app_abfrage"
    assert len(runtime.anfragen) == 1                     # kein zweiter Modellaufruf, kein Modelltext über die Daten


def test_ablauf_termine_morgen(werkzeuge):
    morgen = berlin_heute() + timedelta(days=1)
    werkzeuge.calendar_manager.event_speichern({"titel": "Training", "datum": morgen.isoformat(), "startzeit": "17:00",
                                               "kategorie": "Termine", "wiederholung": {"typ": "keine"}})
    frage = "Welche Termine habe ich morgen?"
    runtime = Skript(_antwort(calls=[_aufruf("list_appointments", {"von": "morgen"})]))
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed" and abschluss["answer"].endswith("- 17:00 Training")
    assert len(runtime.anfragen) == 1


def test_ablauf_kombinierte_abfrage_wartet_auf_beide_uebersichten(werkzeuge):
    # Paket 1b (bewusst geändert): „morgen“ aus der Anfrage gilt auch für die ToDo-Liste (fällig bis morgen) – vorher
    # hing das davon ab, ob das Modell bis_datum setzte. Deshalb ist das ToDo hier morgen fällig.
    morgen = berlin_heute() + timedelta(days=1)
    _todo("Bio lernen", datum=morgen.isoformat())
    frage = "Welche ToDos und Termine habe ich morgen?"
    runtime = Skript(
        _antwort(calls=[_aufruf("list_appointments", {"von": "morgen"}, 1)]),
        _antwort(calls=[_aufruf("list_todos", {}, 2)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed" and len(runtime.anfragen) == 2
    todos, termine = abschluss["answer"].split("\n\n")       # feste Reihenfolge: erst ToDos, dann Termine
    assert todos.startswith(f"Offene ToDos fällig bis {morgen.strftime('%d.%m.%Y')} (1):")
    assert termine.startswith(f"Termine {morgen.strftime('%d.%m.%Y')}:")


def test_ablauf_abfrage_ohne_werkzeug_nennt_keine_erfundenen_eintraege(werkzeuge):
    frage = "Welche ToDos habe ich?"
    runtime = Skript(_antwort("Du hast: Steuererklärung, Auto waschen."))
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "TASK_NOT_FULFILLED"
    assert "Steuererklärung" not in abschluss["answer"] and "nicht abrufen" in abschluss["answer"]
    assert len(runtime.anfragen) == 2                     # genau eine Korrekturrunde


def test_ablauf_todo_verschieben(werkzeuge):
    todo_id = _todo("Einkaufen")
    frage = "Verschiebe das ToDo Einkaufen auf Freitag"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Einkaufen"}, 1)]),
        _antwort(calls=[_aufruf("update_todo", {"todo_id": f"id={todo_id}", "datum": "Freitag"}, 2)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed"
    assert abschluss["answer"].startswith("ToDo „Einkaufen“ geändert: fällig ")
    assert ToDoService().get_all_todos(status="aktiv")[0].datum == _tag("Freitag").isoformat()
    assert len(runtime.anfragen) == 2


def test_ablauf_nur_gesucht_ist_nicht_geaendert(werkzeuge):
    _todo("Einkaufen")
    frage = "Verschiebe das ToDo Einkaufen auf Freitag"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Einkaufen"}, 1)]),
        _antwort("Ich habe das ToDo gefunden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "ACTION_NOT_EXECUTED"
    assert sum(1 for a in runtime.anfragen if a["question"] == KORREKTUR_AKTION_AUSSTEHEND) == 1
    assert ToDoService().get_all_todos(status="aktiv")[0].datum == ""


def test_ablauf_notiz_ergaenzen(werkzeuge):
    note_id = _notiz("Einkauf", "Brot")
    frage = "Füge meiner Notiz Einkauf hinzu: Milch"
    aufgerufen = []
    runtime = Skript(
        _antwort(calls=[_aufruf("search_notes", {"query": "Einkauf"}, 1)]),
        _antwort(calls=[_aufruf("append_to_note", {"note_id": f"id={note_id}", "text": "Milch"}, 2)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge, aufgerufen))
    assert abschluss["status"] == "completed"
    assert abschluss["answer"] == "An die Notiz „Einkauf“ angehängt (5 Zeichen): „Milch“"
    assert aufgerufen == ["search_notes", "append_to_note"]
    assert NoteService().get_note(note_id).inhalt == "Brot\n\nMilch"
    assert len(NoteService().get_all_notes()) == 1        # keine neue Notiz angelegt (vorheriger Fehler)
