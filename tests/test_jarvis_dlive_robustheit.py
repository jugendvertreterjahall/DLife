"""E26 Paket 1b – Befunde der Live-Serie Paket 1 (08.12.2026, echtes Ollama, Wegwerfdaten) als Regressionstests.

Live gefunden (scratchpad e26/p1_live, je Lauf frische Wegwerfdaten):
- llama3.2, N1 „Verschiebe das ToDo Chemie auf Freitag“ (gibt es nicht): das Modell änderte „Bio lernen“ und leerte
  Datum, Priorität und Kategorie (alle Felder als "" übergeben) – Status „completed“.
- llama3.2, A1 „Verschiebe das ToDo Einkaufen auf Freitag“: Datum entfernt statt gesetzt – „completed“.
- llama3.2, U2 „Welche Termine habe ich morgen?“: heute abgefragt, leere Übersicht von heute als Erfolg.
- qwen2.5:7b, N1: Rückfrage „Möchtest du die ID jetzt eingeben …?“ ohne jeden Werkzeugaufruf – „completed“.

Nachweisarten: Logik (Datumsangaben) · echte Werkzeuge auf Wegwerf-Datenbank/-Kalender · echter Chat-Pfad mit echten
Werkzeugen und einem ATTRAPPEN-Modell, das die live beobachteten Aufrufe nachspielt (kein Live-Modell).
"""
from __future__ import annotations

import queue
import threading
from datetime import date, timedelta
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
from src.infrastructure.ai import anfragedatum
from src.infrastructure.ai.agentensteuerung import KORREKTUR_RUECKFRAGE_OHNE_WERKZEUG
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.database.repository import DatabaseManager

DIENSTAG = date(2026, 12, 8)          # fester Bezugstag für die Logiktests (ein Dienstag)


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
    tools = DLiveInternalTools()
    tools.calendar_manager = KalenderManager(
        kalender_ordner=tmp_path / "kalender", todo_ordner=tmp_path / "todos", hobby_ordner=tmp_path / "hobby",
        lernplan_ordner=tmp_path / "lernplan", todo_service=tools.todo_service,
    )
    return tools


def _todo(titel, **felder):
    return ToDoService().add_todo(ToDoDTO(titel=titel, **felder))


def _todos():
    return {t.titel: t for s in ("aktiv", "erledigt") for t in ToDoService().get_all_todos(status=s)}


def _tag(angabe):
    return datum_aus_natuerlicher_angabe(angabe, heute=berlin_heute(), allow_bare_weekday=True)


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


def _executor(frage, tools):
    def executor(name, argumente):
        return tools.execute_result(name, argumente, user_request=frage)
    executor.tool_schemas = tools.tool_schemas_for_request(frage)
    executor.direct_intent = None
    return executor


# ================================================================== Logik: Tages- und Zeitraumangaben der Anfrage
@pytest.mark.parametrize("frage, erwartet", [
    ("Welche Termine habe ich morgen?", (date(2026, 12, 9), date(2026, 12, 9))),
    ("Was steht übermorgen an?", (date(2026, 12, 10), date(2026, 12, 10))),
    ("Was habe ich heute?", (DIENSTAG, DIENSTAG)),
    ("Was hatte ich gestern?", (date(2026, 12, 7), date(2026, 12, 7))),
    ("Welche Termine habe ich am Freitag?", (date(2026, 12, 11), date(2026, 12, 11))),
    ("Welche Termine habe ich am Dienstag?", (date(2026, 12, 15), date(2026, 12, 15))),   # wie die Werkzeuge: nach heute
    ("Was habe ich diesen Dienstag?", (DIENSTAG, DIENSTAG)),
    ("Welche Termine habe ich nächste Woche Freitag?", (date(2026, 12, 18), date(2026, 12, 18))),
    ("Welche Termine habe ich diese Woche?", (DIENSTAG, date(2026, 12, 13))),
    ("Welche Termine habe ich nächste Woche?", (date(2026, 12, 14), date(2026, 12, 20))),
    ("Was steht am Wochenende an?", (date(2026, 12, 12), date(2026, 12, 13))),
    ("Was steht in den nächsten 3 Tagen an?", (DIENSTAG, date(2026, 12, 11))),
    ("Welche ToDos sind bis Freitag fällig?", (DIENSTAG, date(2026, 12, 11))),
    ("Was habe ich von Montag bis Mittwoch?", (date(2026, 12, 14), date(2026, 12, 16))),
    ("Welche Termine habe ich am 12.12.?", (date(2026, 12, 12), date(2026, 12, 12))),
    ("Termine am 05.01.", (date(2027, 1, 5), date(2027, 1, 5))),                    # ohne Jahr: nicht ein Jahr zurück
    ("Termine am 2026-12-24", (date(2026, 12, 24), date(2026, 12, 24))),
])
def test_zeitraum_aus_der_anfrage(frage, erwartet):
    assert anfragedatum.zeitraum(frage, DIENSTAG) == erwartet


@pytest.mark.parametrize("frage", ["Welche Termine habe ich?", "Was habe ich übermorgen und morgen?", "", None])
def test_kein_oder_mehrdeutiger_zeitraum_entscheidet_nichts(frage):
    assert anfragedatum.zeitraum(frage, DIENSTAG) is None


def test_wochenende_am_wochenende_selbst():
    samstag = date(2026, 12, 12)
    assert anfragedatum.zeitraum("Was steht am Wochenende an?", samstag) == (samstag, date(2026, 12, 13))
    assert anfragedatum.zeitraum("Was steht nächstes Wochenende an?", samstag) == (date(2026, 12, 19), date(2026, 12, 20))


@pytest.mark.parametrize("frage, erwartet", [
    ("Verschiebe das ToDo Einkaufen auf Freitag", date(2026, 12, 11)),
    ("Verschiebe das ToDo Montag Meeting auf Freitag", date(2026, 12, 11)),   # Tag im Titel zählt nicht
    ("Verschiebe den Termin vom Montag auf Mittwoch", date(2026, 12, 9)),
    ("Setze das Datum vom ToDo X auf den 24.12.2026", date(2026, 12, 24)),
    ("Verschiebe das ToDo Einkaufen auf nächste Woche", None),               # Zeitraum, kein Tag
    ("Verschiebe das ToDo Einkaufen", None),
])
def test_zieldatum_einer_verschiebung(frage, erwartet):
    assert anfragedatum.zieldatum(frage, DIENSTAG) == erwartet


def test_ohne_angaben_entfernt_nur_tagesangaben():
    assert anfragedatum.ohne_angaben("Verschiebe das ToDo Chemie auf Freitag", DIENSTAG).split() == [
        "verschiebe", "das", "todo", "chemie", "auf"]


# ================================================================== Werkzeuge: nur der benannte Eintrag, nur verlangte Felder
def test_live_n1_llama_falsches_todo_wird_nicht_geaendert(werkzeuge):
    """Live: update_todo auf „Bio lernen“ mit lauter leeren Feldern, obwohl „Chemie“ verlangt war."""
    morgen = (berlin_heute() + timedelta(days=1)).isoformat()
    bio = _todo("Bio lernen", datum=morgen, prioritaet="Hoch", kategorie="Schule")
    _todo("Einkaufen")
    frage = "Verschiebe das ToDo Chemie auf Freitag"
    vorher = {titel: vars(t) for titel, t in _todos().items()}
    leer = werkzeuge.execute_result("update_todo", {"todo_id": ""}, user_request=frage)
    assert leer["success"] is False and "possible matches" not in leer["error"]["message"]   # keine Liste ALLER ToDos
    falsch = werkzeuge.execute_result("update_todo", {
        "todo_id": bio, "titel": "Bio lernen", "beschreibung": "", "datum": "", "uhrzeit": "", "prioritaet": "",
        "kategorie": "",
    }, user_request=frage)
    assert falsch["success"] is False and falsch["error"]["type"] == "NOT_FOUND"
    assert "not the entry the user named" in falsch["error"]["message"]
    assert {titel: vars(t) for titel, t in _todos().items()} == vorher          # nichts geändert


def test_live_a1_llama_leere_felder_setzen_das_verlangte_datum(werkzeuge):
    """Live: update_todo mit titel=gleich und sonst leeren Feldern → vorher „Datum entfernt“, jetzt Freitag."""
    todo_id = _todo("Einkaufen", prioritaet="Hoch", kategorie="Privat")
    frage = "Verschiebe das ToDo Einkaufen auf Freitag"
    ergebnis = werkzeuge.execute_result("update_todo", {
        "todo_id": todo_id, "titel": "Einkaufen", "datum": "", "uhrzeit": "", "prioritaet": "", "kategorie": "",
    }, user_request=frage)
    assert ergebnis["success"] is True, ergebnis
    freitag = _tag("Freitag")
    gespeichert = _todos()["Einkaufen"]
    assert (gespeichert.datum, gespeichert.prioritaet, gespeichert.kategorie) == (freitag.isoformat(), "Hoch", "Privat")
    assert ergebnis["result"]["text"] == (
        f"ToDo „Einkaufen“ geändert: fällig {wochentag_fuer_datum(freitag)}, {freitag.strftime('%d.%m.%Y')}.")
    assert set(ergebnis["result"]["ignoriert"]) == {"titel", "uhrzeit", "prioritaet", "kategorie"}   # nicht verlangt


def test_genannter_tag_gilt_statt_des_modelldatums(werkzeuge):
    todo_id = _todo("Einkaufen")
    falsches_datum = (_tag("Freitag") + timedelta(days=1)).isoformat()            # Modell hat sich verrechnet
    ergebnis = werkzeuge.execute_result("update_todo", {"todo_id": todo_id, "datum": falsches_datum},
                                        user_request="Verschiebe das ToDo Einkaufen auf Freitag")
    assert ergebnis["success"] is True and _todos()["Einkaufen"].datum == _tag("Freitag").isoformat()


def test_nicht_verlangte_felder_bleiben_und_entfernen_nur_ausdruecklich(werkzeuge):
    # In 8 Tagen – nie „morgen“ (am Donnerstag 10.12. war der Freitag schon morgen: nichts zu ändern).
    todo_id = _todo("Einkaufen", datum=(berlin_heute() + timedelta(days=8)).isoformat(), prioritaet="Niedrig")
    nur_datum = werkzeuge.execute_result("update_todo", {"todo_id": todo_id, "datum": "morgen", "prioritaet": "Hoch"},
                                         user_request="Verschiebe das ToDo Einkaufen auf morgen")
    assert nur_datum["success"] is True and nur_datum["result"]["ignoriert"] == ["prioritaet"]
    assert (_todos()["Einkaufen"].datum, _todos()["Einkaufen"].prioritaet) == (_tag("morgen").isoformat(), "Niedrig")
    entfernt = werkzeuge.execute_result("update_todo", {"todo_id": todo_id, "datum": ""},
                                        user_request="Entferne das Datum vom ToDo Einkaufen")
    assert entfernt["success"] is True and _todos()["Einkaufen"].datum == ""
    nichts = werkzeuge.execute_result("update_todo", {"todo_id": todo_id, "prioritaet": "Hoch"},
                                      user_request="Benenne das ToDo Einkaufen in Wocheneinkauf um")
    assert nichts["success"] is False and "prioritaet" in nichts["error"]["message"]
    assert _todos()["Einkaufen"].prioritaet == "Niedrig"


def test_was_schon_so_ist_wird_nicht_geschrieben(werkzeuge):
    freitag = _tag("Freitag")
    todo_id = _todo("Einkaufen", datum=freitag.isoformat())
    ergebnis = werkzeuge.execute_result("update_todo", {"todo_id": todo_id, "datum": "Freitag"},
                                        user_request="Verschiebe das ToDo Einkaufen auf Freitag")
    assert ergebnis["success"] is True and ergebnis["result"]["unveraendert"] is True
    assert ergebnis["result"]["text"] == (
        f"ToDo „Einkaufen“ war bereits so: fällig {wochentag_fuer_datum(freitag)}, {freitag.strftime('%d.%m.%Y')}. "
        "Nichts geändert.")


@pytest.mark.parametrize("frage", [
    "Hake das ToDo Einkaufen ab", "Hake das Einkaufs-ToDo ab", "Markiere „Einkaufen“ als erledigt",
])
def test_benanntes_todo_darf_erledigt_werden(werkzeuge, frage):
    todo_id = _todo("Einkaufen")
    assert werkzeuge.execute_result("complete_todo", {"todo_id": todo_id}, user_request=frage)["success"] is True
    assert _todos()["Einkaufen"].status == "erledigt"


def test_nicht_benanntes_todo_wird_nicht_erledigt_auch_nicht_scheinbar(werkzeuge):
    bio = _todo("Bio lernen")
    fertig = _todo("Altes ToDo")
    ToDoService().set_status(fertig, "erledigt")
    frage = "Hake das ToDo Chemie ab"
    assert werkzeuge.execute_result("complete_todo", {"todo_id": bio}, user_request=frage)["error"]["type"] == "NOT_FOUND"
    assert werkzeuge.execute_result("complete_todo", {"todo_id": fertig}, user_request=frage)["success"] is False
    assert _todos()["Bio lernen"].status == "aktiv"
    # Mit der ID in der Anfrage ist der Eintrag benannt.
    assert werkzeuge.execute_result("complete_todo", {"todo_id": bio},
                                    user_request=f"Hake das ToDo {bio} ab")["success"] is True


def test_anhaengen_nur_an_die_im_auftragsteil_genannte_notiz(werkzeuge):
    einkauf = NoteService().add_note(NoteDTO(titel="Einkauf", inhalt="Brot"))
    bio = NoteService().add_note(NoteDTO(titel="Bio", inhalt="Zelle"))
    frage = "Füge meiner Notiz Einkauf hinzu: Bio-Joghurt"
    falsch = werkzeuge.execute_result("append_to_note", {"note_id": bio, "text": "Bio-Joghurt"}, user_request=frage)
    assert falsch["success"] is False and NoteService().get_note(bio).inhalt == "Zelle"   # „Bio“ steht nur im Text
    richtig = werkzeuge.execute_result("append_to_note", {"note_id": einkauf, "text": "Bio-Joghurt"}, user_request=frage)
    assert richtig["success"] is True and NoteService().get_note(einkauf).inhalt == "Brot\n\nBio-Joghurt"


def test_live_u2_llama_genannter_tag_gilt_fuer_die_terminuebersicht(werkzeuge):
    morgen = berlin_heute() + timedelta(days=1)
    werkzeuge.calendar_manager.event_speichern({"titel": "Zahnarzt", "datum": morgen.isoformat(), "startzeit": "09:30",
                                               "kategorie": "Termine", "wiederholung": {"typ": "keine"}})
    ergebnis = werkzeuge.execute_result("list_appointments", {"von": berlin_heute().isoformat()},
                                        user_request="Welche Termine habe ich morgen?")
    assert ergebnis["success"] is True
    assert ergebnis["result"]["von"] == ergebnis["result"]["bis"] == morgen.isoformat()
    assert ergebnis["result"]["text"].startswith(f"Termine {morgen.strftime('%d.%m.%Y')}:")
    # Ohne Tagesangabe in der Anfrage gilt wie bisher die Angabe des Modells.
    ohne = werkzeuge.execute_result("list_appointments", {"von": "morgen"}, user_request="Welche Termine habe ich?")
    assert ohne["result"]["von"] == morgen.isoformat()


def test_genannter_tag_gilt_fuer_die_todo_uebersicht(werkzeuge):
    _todo("Bio lernen", datum=_tag("morgen").isoformat())
    _todo("Später", datum=(berlin_heute() + timedelta(days=30)).isoformat())
    ergebnis = werkzeuge.execute_result("list_todos", {}, user_request="Welche ToDos habe ich morgen?")
    assert [e["titel"] for e in ergebnis["result"]["eintraege"]] == ["Bio lernen"]
    alle = werkzeuge.execute_result("list_todos", {}, user_request="Welche ToDos habe ich?")
    assert alle["result"]["anzahl"] == 2


# ================================================================== Abläufe: echter Chat-Pfad, ATTRAPPE spielt die Live-Aufrufe nach
def test_ablauf_live_n1_qwen_rueckfrage_ohne_suche_bekommt_eine_korrektur(werkzeuge):
    _todo("Bio lernen")
    frage = "Verschiebe das ToDo Chemie auf Freitag"
    runtime = Skript(
        _antwort("Dafür benötige ich die ID des ToDos. Möchtest du die ID jetzt eingeben, oder soll ich sie suchen?"),
        _antwort(calls=[_aufruf("search_todos", {"query": "Chemie"})]),
        _antwort("Ich habe kein ToDo „Chemie“ gefunden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert runtime.anfragen[1]["question"] == KORREKTUR_RUECKFRAGE_OHNE_WERKZEUG
    assert abschluss["status"] == "failed" and abschluss["errors"][0]["type"] == "ACTION_NOT_EXECUTED"
    assert _todos()["Bio lernen"].datum == ""


def test_ablauf_echte_unklarheit_bleibt_nach_der_korrektur_eine_rueckfrage(werkzeuge):
    frage = "Verschiebe das ToDo auf Freitag"
    runtime = Skript(_antwort("Welches ToDo meinst du?"))
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert len(runtime.anfragen) == 2 and abschluss["answer"] == "Welches ToDo meinst du?"


def test_ablauf_live_n1_llama_falsches_todo_endet_ehrlich_ohne_aenderung(werkzeuge):
    bio = _todo("Bio lernen", prioritaet="Hoch", kategorie="Schule")
    frage = "Verschiebe das ToDo Chemie auf Freitag"
    runtime = Skript(
        _antwort(calls=[_aufruf("update_todo", {"todo_id": "Chemie", "datum": "Freitag"}, 1)]),
        _antwort(calls=[_aufruf("search_todos", {"query": "Chemie"}, 2)]),
        _antwort(calls=[_aufruf("update_todo", {"todo_id": bio, "titel": "Bio lernen", "datum": "", "prioritaet": "",
                                                "kategorie": ""}, 3)]),
        _antwort("Das ToDo wurde verschoben."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "failed"
    gespeichert = _todos()["Bio lernen"]
    assert (gespeichert.datum, gespeichert.prioritaet, gespeichert.kategorie) == ("", "Hoch", "Schule")


def test_ablauf_live_a1_llama_verschieben_gelingt_trotz_leerer_felder(werkzeuge):
    todo_id = _todo("Einkaufen")
    frage = "Verschiebe das ToDo Einkaufen auf Freitag"
    runtime = Skript(
        _antwort(calls=[_aufruf("update_todo", {"todo_id": todo_id, "titel": "Einkaufen", "datum": "", "uhrzeit": "",
                                                "prioritaet": "", "kategorie": ""})]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed" and abschluss["answer"].startswith("ToDo „Einkaufen“ geändert: fällig ")
    assert _todos()["Einkaufen"].datum == _tag("Freitag").isoformat()


def test_ablauf_live_u2_llama_termine_morgen_trotz_falschem_modelldatum(werkzeuge):
    morgen = berlin_heute() + timedelta(days=1)
    werkzeuge.calendar_manager.event_speichern({"titel": "Zahnarzt", "datum": morgen.isoformat(), "startzeit": "09:30",
                                               "kategorie": "Termine", "wiederholung": {"typ": "keine"}})
    frage = "Welche Termine habe ich morgen?"
    runtime = Skript(_antwort(calls=[_aufruf("list_appointments", {"von": berlin_heute().isoformat()})]))
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed"
    assert abschluss["answer"] == f"Termine {morgen.strftime('%d.%m.%Y')}:\n" + \
        f"{wochentag_fuer_datum(morgen)}, {morgen.strftime('%d.%m.%Y')}\n- 09:30 Zahnarzt"


# ================================================================== Zweite Live-Runde (08.12., nach 1b): weitere Befunde
@pytest.mark.parametrize("frage, modell_status, erwartet", [
    ("Welche ToDos habe ich?", "alle", "aktiv"),                     # live Qwen3.5: „alle“ statt offener ToDos
    ("Welche ToDos sind noch nicht erledigt?", "erledigt", "aktiv"),
    ("Welche ToDos muss ich noch machen?", "alle", "aktiv"),
    ("Welche ToDos habe ich erledigt?", "aktiv", "erledigt"),
    ("Zeig mir alle ToDos, auch die erledigten", "aktiv", "alle"),
    ("Zeig mir alle ToDos", "alle", "alle"),                         # nur „alle“: das Modell entscheidet
    ("Zeig mir alle ToDos", "aktiv", "aktiv"),
])
def test_todo_uebersicht_status_aus_der_anfrage(werkzeuge, frage, modell_status, erwartet):
    _todo("Bio lernen")
    fertig = _todo("Altes ToDo")
    ToDoService().set_status(fertig, "erledigt")
    ergebnis = werkzeuge.execute_result("list_todos", {"status": modell_status}, user_request=frage)
    kopf = {"aktiv": "Offene ToDos (1):", "erledigt": "Erledigte ToDos (1):", "alle": "Alle ToDos (2):"}[erwartet]
    assert ergebnis["result"]["text"].startswith(kopf)


def test_live_qwen35_parametername_mit_leerzeichen(werkzeuge):
    ergebnis = werkzeuge.execute_result("list_appointments", {" von": "morgen"}, user_request="Welche Termine habe ich morgen?")
    assert ergebnis["success"] is True and ergebnis["result"]["von"] == _tag("morgen").isoformat()
    assert any("Leerzeichen entfernt" in h for h in ergebnis["hinweise"])


def test_live_qwen25_erfundene_id_aber_notiz_beim_namen_genannt(werkzeuge):
    einkauf = NoteService().add_note(NoteDTO(titel="Einkauf", inhalt="Brot"))
    NoteService().add_note(NoteDTO(titel="Einkauf Getränke", inhalt="Wasser"))
    frage = "Füge meiner Notiz Einkauf hinzu: Milch und Eier"
    ergebnis = werkzeuge.execute_result("append_to_note", {"note_id": "1234567890abcdef12345678", "text": "Milch und Eier"},
                                        user_request=frage)
    assert ergebnis["success"] is True and ergebnis["result"]["id"] == einkauf
    assert NoteService().get_note(einkauf).inhalt == "Brot\n\nMilch und Eier"


def test_erfundene_id_und_mehrdeutige_anfrage_bleibt_nicht_gefunden(werkzeuge):
    bio = NoteService().add_note(NoteDTO(titel="Bio", inhalt="Zelle"))
    mathe = NoteService().add_note(NoteDTO(titel="Mathe", inhalt="Formeln"))
    ergebnis = werkzeuge.execute_result("append_to_note", {"note_id": "abc123", "text": "x"},
                                        user_request="Füge meiner Notiz Bio und meiner Notiz Mathe hinzu: x")
    assert ergebnis["success"] is False and ergebnis["error"]["type"] == "NOT_FOUND"
    assert (NoteService().get_note(bio).inhalt, NoteService().get_note(mathe).inhalt) == ("Zelle", "Formeln")
    # Auch ToDos: erfundene ID, aber das ToDo steht mit ganzem Titel in der Anfrage.
    todo_id = _todo("Einkaufen")
    verschoben = werkzeuge.execute_result("update_todo", {"todo_id": "todo_123", "datum": "Freitag"},
                                          user_request="Verschiebe das ToDo Einkaufen auf Freitag")
    assert verschoben["success"] is True and verschoben["result"]["id"] == todo_id


def test_live_llama_angehaengt_wird_genau_der_text_des_nutzers(werkzeuge):
    einkauf = NoteService().add_note(NoteDTO(titel="Einkauf", inhalt="Brot"))
    frage = "Füge meiner Notiz Einkauf hinzu: Milch und Eier"
    runtime = Skript(
        _antwort(calls=[_aufruf("append_to_note", {"note_id": "Notiz Einkauf", "text": "Einkauf: Milch und Eier"})]),
        _antwort("Sollte nicht mehr gefragt werden."),
    )
    abschluss = _chat(frage, runtime, _executor(frage, werkzeuge))
    assert abschluss["status"] == "completed"
    assert abschluss["answer"] == "An die Notiz „Einkauf“ angehängt (14 Zeichen): „Milch und Eier“"
    assert NoteService().get_note(einkauf).inhalt == "Brot\n\nMilch und Eier"
    zitiert = werkzeuge.execute_result("append_to_note", {"note_id": einkauf, "text": "Käse"},
                                       user_request="Füge meiner Notiz Einkauf hinzu: „Käse und Butter“")
    assert zitiert["result"]["text"].endswith("„Käse und Butter“")
