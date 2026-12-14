"""E26 Paket 2 – Termine ändern, Einträge löschen (mit Bestätigung), Befund „Bio lernen“ (08.12.2026).

Vorher: „Verschiebe den Termin Zahnarzt auf Freitag“ und „Lösche das ToDo X“ bekamen kein Werkzeug (Jarvis meldete
ehrlich, dass keines freigegeben ist); „Verschiebe meinen Zahnarzttermin …“ wurde gar nicht als Termin erkannt;
„Hake das ToDo Bio lernen ab“ galt wegen „lernen“ im Titel als mehrstufiger Auftrag.
Jetzt: search_appointments, update_appointment, delete_todo, delete_appointment, delete_note. Löschen ist KRITISCH und
läuft nur nach Bestätigung des Nutzers (Register wie im Hauptprogramm); Notizen kommen in den Papierkorb.

Nachweisarten: Logik (Erkennung, Routing, Klassifikation) · echte Werkzeuge und echtes Werkzeugregister auf Wegwerfdaten ·
Abläufe durch den echten Chat-Pfad mit ATTRAPPEN-Modell (kein Live-Modell) und einer Attrappe für den Bestätigungsklick.
"""
from __future__ import annotations

import json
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
from src.infrastructure.ai.agentensteuerung import SCHREIBWERKZEUGE
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp, klassifiziere
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.tool_registry import (
    FRAGEN,
    AktionsProtokoll,
    Risiko,
    ToolBerechtigungen,
    ToolRegistry,
    dlive_werkzeuge_registrieren,
)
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


@pytest.fixture
def register(tmp_path, werkzeuge):
    registry = ToolRegistry(ToolBerechtigungen(tmp_path / "berechtigungen.json"), AktionsProtokoll(tmp_path / "aktionen.jsonl"))
    dlive_werkzeuge_registrieren(registry, werkzeuge)
    return registry


def _tag(angabe):
    return datum_aus_natuerlicher_angabe(angabe, heute=berlin_heute(), allow_bare_weekday=True)


def _todo(titel, **felder):
    return ToDoService().add_todo(ToDoDTO(titel=titel, **felder))


def _todos():
    return {t.titel: t for s in ("aktiv", "erledigt") for t in ToDoService().get_all_todos(status=s)}


def _termin(werkzeuge, titel, tage=1, startzeit="09:30", **felder):
    termin = {"titel": titel, "datum": (berlin_heute() + timedelta(days=tage)).isoformat(), "startzeit": startzeit,
              "kategorie": "Termine", "wiederholung": {"typ": "keine"}, **felder}
    werkzeuge.calendar_manager.event_speichern(termin)
    return termin["id"]


def _termine(werkzeuge):
    return {e["titel"]: e for _, e in werkzeuge.calendar_manager.alle_events_roh()}


def _namen(frage):
    return sorted(s["function"]["name"] for s in DLiveInternalTools().tool_schemas_for_request(frage))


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
    def __init__(self, *antworten):
        self.antworten = list(antworten)
        self.anfragen = []

    def answer(self, question, **kwargs):
        self.anfragen.append({"question": question, **kwargs})
        return self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]


def _executor_wie_hauptprogramm(frage, werkzeuge, registry, klick=None):
    """Wie ``_make_dlive_chat_tool_executor`` im Hauptprogramm: Freigabe am Register (bei „fragen“ der Bestätigungs-
    dialog – hier die Attrappe ``klick``), dann das Werkzeug, dann der Protokolleintrag."""
    dialoge = []

    def bestaetiger(spec, argumente, beschreibung):
        dialoge.append(beschreibung)
        return bool(klick)

    def executor(name, argumente):
        sperre, entscheidung = registry.freigabe(name, argumente, bestaetiger=bestaetiger)
        if sperre is not None:
            return sperre
        ergebnis = werkzeuge.execute_result(name, argumente, user_request=frage)
        registry.protokolliere_extern(name, argumente, ergebnis, entscheidung)
        return ergebnis
    executor.tool_schemas = werkzeuge.tool_schemas_for_request(frage)
    executor.direct_intent = DLiveInternalTools.direct_action_for_request(frage)
    executor.dialoge = dialoge
    return executor


# ================================================================== Logik: Erkennung, Routing, Klassifikation
@pytest.mark.parametrize("frage, erwartet", [
    ("Lösche das ToDo Einkaufen", ["delete_todo", "search_todos"]),
    ("Kannst du das ToDo Einkaufen löschen?", ["delete_todo", "search_todos"]),
    ("Entferne meinen Zahnarzttermin", ["delete_appointment", "search_appointments"]),
    ("Lösch bitte den Kalendereintrag Training", ["delete_appointment", "search_appointments"]),
    ("Lösche meine Notiz Einkauf", ["delete_note", "search_notes"]),
    ("Verschiebe den Termin Zahnarzt auf Freitag", ["search_appointments", "update_appointment"]),
    ("Verschiebe meinen Zahnarzttermin auf Freitag", ["search_appointments", "update_appointment"]),
    ("Ändere die Uhrzeit vom Termin Zahnarzt auf 10 Uhr", ["search_appointments", "update_appointment"]),
    ("Benenne den Termin Zahnarzt in Kieferorthopäde um", ["search_appointments", "update_appointment"]),
    ("Lösche das Datum vom ToDo Einkaufen", ["search_todos", "update_todo"]),       # Feld, nicht der Eintrag
    ("Verschiebe das ToDo Einkaufen auf Freitag", ["search_todos", "update_todo"]),
    ("Welche Arzttermine habe ich morgen?", ["list_appointments"]),                   # zusammengesetztes Wort
])
def test_routing_aendern_und_loeschen(frage, erwartet):
    assert _namen(frage) == erwartet


@pytest.mark.parametrize("frage", [
    "Lösche nicht das ToDo Einkaufen",
    "Entferne den Satz Milch aus meiner Notiz Einkauf",     # Inhalt entfernen ≠ Notiz löschen
    "Lösche alle erledigten ToDos",                          # Massenlöschung
    "Was bedeutet löschen?",
])
def test_kein_loeschwerkzeug(frage):
    assert not {"delete_todo", "delete_appointment", "delete_note"} & set(_namen(frage))


def test_massenloeschung_bekommt_ehrlichen_hinweis_statt_ausfuehrung():
    absicht = DLiveInternalTools.direct_action_for_request("Lösche alle erledigten ToDos")
    assert absicht["kind"] == "clarification" and absicht["pending"] is None
    assert "nichts gelöscht" in absicht["prompt"]


@pytest.mark.parametrize("frage", [
    "Hake das ToDo Bio lernen ab",                 # Befund: vorher MEHRSTUFIG wegen „lernen“ im Titel
    "Lösche das ToDo Mathe lernen",
    "Verschiebe meinen Zahnarzttermin auf Freitag",
    "Lösche meine Notiz Lernplan Bio",
])
def test_bearbeitungen_sind_dlive_aktionen(frage):
    assert klassifiziere(frage).typ is Aufgabentyp.APP_AKTION


def test_erster_gegenstand_entscheidet():
    assert dlive_absicht.erster_gegenstand(dlive_absicht.normalisieren("Verschiebe den Termin ToDo-Review auf Freitag")) == "termin"
    assert dlive_absicht.erster_gegenstand(dlive_absicht.normalisieren("Verschiebe das ToDo Termin vorbereiten")) == "todo"


def test_neue_werkzeuge_eingestuft_und_loeschen_fragt_immer(register):
    for name, risiko in {"search_appointments": Risiko.LESEN, "update_appointment": Risiko.SCHREIBEN,
                         "delete_todo": Risiko.KRITISCH, "delete_appointment": Risiko.KRITISCH,
                         "delete_note": Risiko.KRITISCH}.items():
        assert register.spec(name).risiko is risiko
    for name in ("delete_todo", "delete_appointment", "delete_note"):
        assert register.berechtigungen.stufe(register.spec(name)) == FRAGEN
    assert {"update_appointment", "delete_todo", "delete_appointment", "delete_note"} <= SCHREIBWERKZEUGE


# ================================================================== Werkzeuge: Termine
def test_termine_suchen_mit_id_und_serie(werkzeuge):
    zahnarzt = _termin(werkzeuge, "Zahnarzt", beschreibung="Kontrolle")
    _termin(werkzeuge, "Training", wiederholung={"typ": "woechentlich", "wochentage": [0]})
    ergebnis = werkzeuge.tool_search_appointments("Zahnarzt")
    assert ergebnis.splitlines()[0] == "Found appointments (1):" and f"id={zahnarzt}" in ergebnis
    assert "repeats=woechentlich" in werkzeuge.tool_search_appointments("Training")
    assert werkzeuge.tool_search_appointments("Chemie") == "No matching appointments found."


def test_termin_verschieben_nach_der_anfrage_und_zurueckgelesen(werkzeuge):
    # In 8 Tagen – nie der nächste Freitag (am Donnerstag 10.12. war „morgen“ schon Freitag: „war bereits so“).
    termin_id = _termin(werkzeuge, "Zahnarzt", tage=8, ort="Praxis Weber")
    frage = "Verschiebe den Termin Zahnarzt auf Freitag"
    ergebnis = werkzeuge.execute_result("update_appointment", {"termin_id": termin_id, "datum": "", "ort": ""},
                                        user_request=frage)
    assert ergebnis["success"] is True, ergebnis
    freitag = _tag("Freitag")
    gespeichert = _termine(werkzeuge)["Zahnarzt"]
    assert (gespeichert["datum"], gespeichert["ort"], gespeichert["id"]) == (freitag.isoformat(), "Praxis Weber", termin_id)
    assert ergebnis["result"]["text"] == (
        f"Termin „Zahnarzt“ geändert: am {wochentag_fuer_datum(freitag)}, {freitag.strftime('%d.%m.%Y')}.")


def test_termin_uhrzeit_und_titel_aendern(werkzeuge):
    termin_id = _termin(werkzeuge, "Zahnarzt")
    zeit = werkzeuge.execute_result("update_appointment", {"termin_id": termin_id, "startzeit": "10:00"},
                                    user_request="Ändere die Uhrzeit vom Termin Zahnarzt auf 10 Uhr")
    assert zeit["success"] is True and _termine(werkzeuge)["Zahnarzt"]["startzeit"] == "10:00"
    titel = werkzeuge.execute_result("update_appointment", {"termin_id": termin_id, "titel": "Kieferorthopäde"},
                                     user_request="Benenne den Termin Zahnarzt in Kieferorthopäde um")
    assert titel["success"] is True and set(_termine(werkzeuge)) == {"Kieferorthopäde"}     # Datei umbenannt, kein Doppel
    assert titel["result"]["text"] == "Termin „Zahnarzt“ geändert: neuer Titel „Kieferorthopäde“."


def test_termin_aenderung_grenzen(werkzeuge):
    # In 8 Tagen – nie der nächste Freitag (sonst „war bereits so“ statt der geprüften Grenze; Donnerstag 10.12.)
    termin_id = _termin(werkzeuge, "Zahnarzt", tage=8)
    serie = _termin(werkzeuge, "Training", tage=8, wiederholung={"typ": "woechentlich", "wochentage": [0]})
    vorher = json.dumps(_termine(werkzeuge), sort_keys=True)
    falsch = werkzeuge.execute_result("update_appointment", {"termin_id": termin_id, "datum": "Freitag"},
                                      user_request="Verschiebe den Termin Training auf Freitag")
    assert falsch["error"]["type"] == "NOT_FOUND"                            # nicht der genannte Termin
    verschoben = werkzeuge.execute_result("update_appointment", {"termin_id": serie, "datum": "Freitag"},
                                          user_request="Verschiebe den Termin Training auf Freitag")
    assert verschoben["error"]["type"] == "NOT_SUPPORTED" and verschoben["error"]["recoverable"] is False
    gestern = werkzeuge.execute_result("update_appointment", {"termin_id": termin_id, "datum": "gestern"},
                                       user_request="Verschiebe den Termin Zahnarzt auf gestern")
    assert gestern["success"] is False and "Vergangenheit" in gestern["error"]["message"]
    nur_ort = werkzeuge.execute_result("update_appointment", {"termin_id": termin_id, "kategorie": "Schule"},
                                       user_request="Verschiebe den Termin Zahnarzt")
    assert nur_ort["success"] is False and "kategorie" in nur_ort["error"]["message"]
    assert json.dumps(_termine(werkzeuge), sort_keys=True) == vorher         # nichts geschrieben
    # Titel und Uhrzeit einer Serie dürfen sich ändern (gelten für die ganze Serie).
    zeit = werkzeuge.execute_result("update_appointment", {"termin_id": serie, "startzeit": "18:00"},
                                    user_request="Ändere die Uhrzeit vom Termin Training auf 18:00")
    assert zeit["success"] is True and zeit["result"]["text"].startswith("Termin „Training“ (ganze Serie) geändert")


def test_termin_war_bereits_so(werkzeuge):
    termin_id = _termin(werkzeuge, "Zahnarzt", startzeit="10:00")
    ergebnis = werkzeuge.execute_result("update_appointment", {"termin_id": termin_id, "startzeit": "10:00"},
                                        user_request="Ändere die Uhrzeit vom Termin Zahnarzt auf 10 Uhr")
    assert ergebnis["success"] is True and ergebnis["result"]["unveraendert"] is True
    assert ergebnis["result"]["text"] == "Termin „Zahnarzt“ war bereits so: Beginn 10:00. Nichts geändert."


# ================================================================== Werkzeuge: Löschen (direkt, ohne Register)
def test_todo_loeschen_nur_das_genannte(werkzeuge):
    einkaufen, bio = _todo("Einkaufen"), _todo("Bio lernen")
    frage = "Lösche das ToDo Einkaufen"
    assert werkzeuge.execute_result("delete_todo", {"todo_id": bio}, user_request=frage)["error"]["type"] == "NOT_FOUND"
    ergebnis = werkzeuge.execute_result("delete_todo", {"todo_id": einkaufen}, user_request=frage)
    assert ergebnis["success"] is True and ergebnis["result"]["text"] == "ToDo „Einkaufen“ gelöscht."
    assert set(_todos()) == {"Bio lernen"}


def test_termin_loeschen_auch_serie_mit_klarem_text(werkzeuge):
    zahnarzt = _termin(werkzeuge, "Zahnarzt")
    training = _termin(werkzeuge, "Training", wiederholung={"typ": "woechentlich", "wochentage": [0]})
    assert werkzeuge.execute_result("delete_appointment", {"termin_id": zahnarzt},
                                    user_request="Lösche den Termin Zahnarzt")["success"] is True
    serie = werkzeuge.execute_result("delete_appointment", {"termin_id": training},
                                     user_request="Lösche den Termin Training")
    assert serie["success"] is True and "(ganze Serie ab " in serie["result"]["text"]
    assert _termine(werkzeuge) == {}


def test_notiz_loeschen_heisst_papierkorb_und_ist_wiederherstellbar(werkzeuge):
    note_id = NoteService().add_note(NoteDTO(titel="Einkauf", inhalt="Brot"))
    ergebnis = werkzeuge.execute_result("delete_note", {"note_id": note_id}, user_request="Lösche meine Notiz Einkauf")
    assert ergebnis["success"] is True and "Papierkorb" in ergebnis["result"]["text"]
    assert NoteService().get_note(note_id).im_papierkorb and NoteService().get_all_notes() == []
    NoteService().wiederherstellen(note_id)
    assert NoteService().get_note(note_id).inhalt == "Brot"


def test_bestaetigungstext_nennt_den_eintrag_statt_der_id(werkzeuge, register):
    todo_id = _todo("Einkaufen", datum=_tag("Freitag").isoformat())
    termin_id = _termin(werkzeuge, "Training", wiederholung={"typ": "woechentlich", "wochentage": [0]})
    note_id = NoteService().add_note(NoteDTO(titel="Einkauf", inhalt="Brot"))
    assert register.spec("delete_todo").zusammenfassung({"todo_id": todo_id}).startswith(
        "ToDo „Einkaufen“ (aktiv, fällig ")
    assert "die GANZE Serie wird gelöscht" in register.spec("delete_appointment").zusammenfassung({"termin_id": termin_id})
    assert register.spec("delete_note").zusammenfassung({"note_id": note_id}) == (
        "Notiz „Einkauf“ in den Papierkorb verschieben (dort wiederherstellbar).")
    assert "nicht gefunden" in register.spec("delete_todo").zusammenfassung({"todo_id": "gibt-es-nicht"})


# ================================================================== Abläufe: Chat-Pfad + Register wie im Hauptprogramm
def test_ablauf_termin_verschieben(werkzeuge, register):
    termin_id = _termin(werkzeuge, "Zahnarzt", tage=8)          # nie schon am nächsten Freitag (Donnerstag 10.12.)
    frage = "Verschiebe meinen Zahnarzttermin auf Freitag"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_appointments", {"query": "Zahnarzt"}, 1)]),
        _antwort(calls=[_aufruf("update_appointment", {"termin_id": termin_id, "datum": "Freitag"}, 2)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    executor = _executor_wie_hauptprogramm(frage, werkzeuge, register)
    abschluss = _chat(frage, runtime, executor)
    assert abschluss["status"] == "completed" and abschluss["answer"].startswith("Termin „Zahnarzt“ geändert: am ")
    assert _termine(werkzeuge)["Zahnarzt"]["datum"] == _tag("Freitag").isoformat()
    assert executor.dialoge == []                     # Ändern (SCHREIBEN) braucht keine Bestätigung
    assert abschluss["aufgabe"]["typ"] == "app_aktion"


def test_ablauf_loeschen_abgelehnt_loescht_nichts(werkzeuge, register):
    todo_id = _todo("Einkaufen")
    frage = "Lösche das ToDo Einkaufen"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Einkaufen"}, 1)]),
        _antwort(calls=[_aufruf("delete_todo", {"todo_id": todo_id}, 2)]),
        _antwort("Das ToDo wurde gelöscht."),
    )
    executor = _executor_wie_hauptprogramm(frage, werkzeuge, register, klick=False)
    abschluss = _chat(frage, runtime, executor)
    assert abschluss["status"] == "blocked" and abschluss["errors"][0]["type"] == "NOT_CONFIRMED"
    # Oberflächennachweis 09.12.: ein „Nein“ ist eine Entscheidung, kein Fehler („Aktion fehlgeschlagen …“ vorher).
    assert abschluss["answer"] == ("Nicht ausgeführt: Du hast die Aktion im Bestätigungsdialog abgelehnt – es wurde "
                                   "nichts geändert.")
    assert set(_todos()) == {"Einkaufen"}
    assert executor.dialoge == ["ToDo „Einkaufen“ (aktiv) endgültig löschen. Das lässt sich nicht rückgängig machen."]
    protokoll = register.protokoll.lesen()
    assert protokoll[0]["werkzeug"] == "delete_todo" and protokoll[0]["entscheidung"] == "abgelehnt"


def test_ablauf_loeschen_bestaetigt(werkzeuge, register):
    todo_id = _todo("Einkaufen")
    frage = "Lösche das ToDo Einkaufen"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Einkaufen"}, 1)]),
        _antwort(calls=[_aufruf("delete_todo", {"todo_id": todo_id}, 2)]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    executor = _executor_wie_hauptprogramm(frage, werkzeuge, register, klick=True)
    abschluss = _chat(frage, runtime, executor)
    assert abschluss["status"] == "completed" and abschluss["answer"] == "ToDo „Einkaufen“ gelöscht."
    assert _todos() == {} and len(executor.dialoge) == 1
    assert register.protokoll.lesen()[0]["entscheidung"] == "bestaetigt"


def test_ablauf_massenloeschung_ohne_modell_und_ohne_aenderung(werkzeuge, register):
    _todo("Einkaufen")
    frage = "Lösche alle meine ToDos"
    runtime = Skript(_antwort("Sollte nie gefragt werden."))
    abschluss = _chat(frage, runtime, _executor_wie_hauptprogramm(frage, werkzeuge, register, klick=True))
    assert runtime.anfragen == [] and "nichts gelöscht" in abschluss["answer"]
    assert set(_todos()) == {"Einkaufen"}


# ================================================================== Befunde der Live-Prüfung Paket 2 (08.12.)
def test_live_qwen35_eigene_rueckbestaetigung_des_modells_ist_kein_erfolg(werkzeuge, register):
    """Live: gesucht, dann „Möchtest du es jetzt endgültig löschen?“ – galt als erledigt, gelöscht war nichts."""
    from src.infrastructure.ai.agentensteuerung import KORREKTUR_KEINE_RUECKBESTAETIGUNG

    todo_id = _todo("Einkaufen")
    frage = "Lösche das ToDo Einkaufen"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Einkaufen"}, 1)]),
        _antwort("Ich habe das ToDo „Einkaufen“ gefunden. Möchtest du es jetzt endgültig löschen?"),
        _antwort(calls=[_aufruf("delete_todo", {"todo_id": todo_id}, 2)]),
    )
    executor = _executor_wie_hauptprogramm(frage, werkzeuge, register, klick=True)
    abschluss = _chat(frage, runtime, executor)
    assert runtime.anfragen[2]["question"] == KORREKTUR_KEINE_RUECKBESTAETIGUNG
    assert abschluss["status"] == "completed" and _todos() == {} and len(executor.dialoge) == 1


def test_rueckbestaetigung_auch_nach_korrektur_bleibt_nicht_erledigt(werkzeuge, register):
    _todo("Einkaufen")
    frage = "Lösche das ToDo Einkaufen"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Einkaufen"}, 1)]),
        _antwort("Soll ich das ToDo wirklich löschen?"),
    )
    abschluss = _chat(frage, runtime, _executor_wie_hauptprogramm(frage, werkzeuge, register, klick=True))
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "ACTION_NOT_EXECUTED"
    assert set(_todos()) == {"Einkaufen"}


def test_auswahlfrage_bleibt_eine_rueckfrage(werkzeuge, register):
    _todo("Einkaufen")
    _todo("Einkaufen Getränke")
    frage = "Lösche das ToDo Einkaufen"
    runtime = Skript(
        _antwort(calls=[_aufruf("search_todos", {"query": "Einkaufen"}, 1)]),
        _antwort("Meinst du „Einkaufen“ oder „Einkaufen Getränke“?"),
    )
    abschluss = _chat(frage, runtime, _executor_wie_hauptprogramm(frage, werkzeuge, register, klick=True))
    assert abschluss["answer"] == "Meinst du „Einkaufen“ oder „Einkaufen Getränke“?" and len(runtime.anfragen) == 2


def test_termin_am_wochentag_im_satz_braucht_keine_rueckfrage():
    # Vorher fragte der Direktpfad bei „am Freitag“ mitten im Satz „Für welchen Tag soll der Termin sein?“.
    absicht = DLiveInternalTools.direct_action_for_request("Lege einen Termin mit dem Titel Zahnarzt am Freitag an")
    assert absicht["kind"] == "execute"
    assert absicht["arguments"] == {"titel": "Zahnarzt", "datum": _tag("Freitag").isoformat()}
