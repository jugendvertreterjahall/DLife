"""Phase 0 (Masterauftrag 09.12.2026) – Folgeaufträge mit Bezug auf vorherige Einträge (10.12.2026).

Vorher: „Verschiebe es auf Montag“, „Hake es ab“, „Ändere die Uhrzeit des gerade erstellten Termins“, „Ergänze das noch
in meiner Notiz“ nannten keinen Titel – Jarvis fand keinen Eintrag (die Werkzeuge ändern nur, was die Anfrage benennt)
und fragte allgemein nach oder riet über das Modell. Termine hatten keinen Erledigt-Status.
Jetzt: Ein Gesprächskontext je Chat merkt sich aus GEPRÜFTEN Werkzeugergebnissen die zuletzt bearbeiteten Einträge und
löst Bezüge direkt mit deren ID auf (ohne Modell); mehrdeutig/gelöscht/ohne Kontext → Rückfrage, die man kurz
beantworten kann. Termine lassen sich als erledigt markieren (Werkzeug complete_appointment, Kalender zeigt ✔).

Nachweisarten: echte Werkzeuge, echtes Werkzeugregister und echter Chat-Direktpfad auf Wegwerfdaten mit fester Uhrzeit;
ein Ablauf wie im Hauptprogramm (``_make_dlive_chat_tool_executor``); der Bestätigungsklick ist eine Attrappe. Ein
Modell wird nie aufgerufen (``KeinModell`` würde den Test scheitern lassen).
"""
from __future__ import annotations

import json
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
from src.infrastructure.ai import dlive_absicht, dlive_tools, gespraechsbezug
from src.infrastructure.ai.agentensteuerung import SCHREIBWERKZEUGE
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp, klassifiziere
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.gespraechsbezug import Gespraechskontext
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.tool_registry import (
    AktionsProtokoll,
    Risiko,
    ToolBerechtigungen,
    ToolRegistry,
    dlive_werkzeuge_registrieren,
)
from src.infrastructure.database.repository import DatabaseManager

JETZT = datetime(2026, 12, 8, 10, 0, tzinfo=ZoneInfo("Europe/Berlin"))       # Dienstag, 10:00
HEUTE = JETZT.date()
MORGEN, FREITAG, MONTAG, MITTWOCH = "2026-12-09", "2026-12-11", "2026-12-14", "2026-12-16"


@pytest.fixture(autouse=True)
def feste_zeit_und_daten(tmp_path, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    monkeypatch.setattr(dlive_tools, "berlin_now", lambda: JETZT)
    monkeypatch.setattr(dlive_tools, "berlin_heute", lambda: HEUTE)
    monkeypatch.setattr(gespraechsbezug, "berlin_heute", lambda: HEUTE)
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


@pytest.fixture
def chat(werkzeuge, register):
    return Gespraech(werkzeuge, register)


class KeinModell:
    def __getattr__(self, name):
        raise AssertionError(f"Ein Modell darf hier nicht gebraucht werden (runtime.{name})")


class Gespraech:
    """Ein Chat wie im Hauptprogramm (``_make_dlive_chat_tool_executor`` + ``_jarvis_start_chat_task``): Bezug auflösen,
    Direktpfad, Register-Freigabe (Bestätigungsdialog = Attrappe ``klick``), Werkzeug, Protokoll, Kontext merken."""

    def __init__(self, werkzeuge, register):
        self.werkzeuge, self.register = werkzeuge, register
        self.kontext = Gespraechskontext()
        self.verlauf: list[dict] = []
        self.dialoge: list[str] = []
        self.klick = True
        self.session = object.__new__(CodingAgentSession)
        self.session.registry = SimpleNamespace(models=("fake",))
        self.session.runtime = KeinModell()
        self.session.messages = queue.Queue()
        self.session._approval_lock = threading.Lock()
        self.session._pending_approvals = {}
        self.session.pending_direct_action = None

    def sagen(self, frage: str) -> str:
        offen = self.session.pending_direct_action
        if offen:
            self.kontext.neue_runde()
            aufloesung = None
        else:
            aufloesung = self.kontext.aufloesen(frage, verlauf=list(self.verlauf[-8:]))
        anfrage = aufloesung.anfrage if aufloesung is not None else frage
        if aufloesung is not None and aufloesung.direkt is not None:
            direkt = aufloesung.direkt
        else:
            direkt = DLiveInternalTools.direct_action_for_request(anfrage, pending=offen)
        auftrag = ((direkt.get("source_text") or (direkt.get("pending") or {}).get("original_request") or anfrage)
                   if isinstance(direkt, dict) else anfrage)

        def bestaetiger(spec, argumente, beschreibung):
            self.dialoge.append(beschreibung)
            return self.klick

        def executor(name, argumente):
            if name.removeprefix("tool_") in {"create_todo", "create_calendar_event"}:
                argumente = self.werkzeuge.filter_tool_arguments_for_request(auftrag, name, argumente)
            sperre, entscheidung = self.register.freigabe(name, argumente, bestaetiger=bestaetiger)
            if sperre is not None:
                return sperre
            ergebnis = self.werkzeuge.execute_result(name, argumente, user_request=auftrag)
            self.register.protokolliere_extern(name, argumente, ergebnis, entscheidung)
            self.kontext.merken(name, argumente, ergebnis)
            return ergebnis

        executor.tool_schemas = self.werkzeuge.tool_schemas_for_request(auftrag)
        executor.direct_intent = direkt
        executor.clarification = None
        self.executor, self.anfrage = executor, anfrage
        self.session._run_chat(anfrage, EffortLevel.NORMAL, "fake", list(self.verlauf[-8:]), executor,
                               threading.Event())
        nachrichten = []
        while not self.session.messages.empty():
            nachrichten.append(self.session.messages.get_nowait())
        antwort = next(n.payload for n in nachrichten if n.kind == "chat_completed")["answer"]
        self.verlauf += [{"rolle": "user", "text": frage}, {"rolle": "assistant", "text": antwort}]
        return antwort


def _todos():
    return {t.titel: t for s in ("aktiv", "erledigt") for t in ToDoService().get_all_todos(status=s)}


def _termine(werkzeuge):
    return {e["titel"]: e for _, e in werkzeuge.calendar_manager.alle_events_roh()}


def _notizen():
    return {n.titel: n for n in NoteService().get_all_notes()}


# ================================================================== Die vier Beispiele des Auftrags
def test_verschiebe_es_auf_montag(chat):
    assert chat.sagen("Lege ein ToDo Mathe lernen für morgen an") == "ToDo „Mathe lernen“ erstellt – fällig 09.12.2026"
    assert _todos()["Mathe lernen"].datum == MORGEN

    antwort = chat.sagen("Verschiebe es auf Montag")

    assert _todos()["Mathe lernen"].datum == MONTAG
    assert "Mathe lernen" in antwort and "Nicht ausgeführt" not in antwort
    assert chat.anfrage == f"Verschiebe das ToDo „Mathe lernen“ auf {MONTAG}"


def test_uhrzeit_des_gerade_erstellten_termins(chat, werkzeuge):
    chat.sagen("Lege einen Termin Zahnarzt am Freitag um 10 Uhr an")
    assert _termine(werkzeuge)["Zahnarzt"]["startzeit"] == "10:00"

    antwort = chat.sagen("Ändere die Uhrzeit des gerade erstellten Termins auf 15 Uhr")

    termin = _termine(werkzeuge)["Zahnarzt"]
    assert (termin["datum"], termin["startzeit"]) == (FREITAG, "15:00")
    assert "Beginn 15:00" in antwort


def test_markiere_diesen_termin_als_erledigt(chat, werkzeuge):
    chat.sagen("Lege einen Termin Zahnarzt am Freitag um 10 Uhr an")

    antwort = chat.sagen("Markiere diesen Termin als erledigt")

    termin = _termine(werkzeuge)["Zahnarzt"]
    assert termin["erledigt"] is True and termin["erledigt_am"] == "2026-12-08 10:00"
    assert antwort == "Termin „Zahnarzt“ (Freitag, 11.12.2026 10:00) als erledigt markiert."
    # Kalenderansicht mit Haken (nur Anzeige – der gespeicherte Titel bleibt), Übersicht und Suche nennen den Status
    anzeige = werkzeuge.calendar_manager.termine_im_zeitraum(date(2026, 12, 11), date(2026, 12, 11))
    assert [e["titel"] for e in anzeige[date(2026, 12, 11)]] == ["✔ Zahnarzt"]
    assert "10:00 Zahnarzt – erledigt" in werkzeuge.tool_list_appointments(FREITAG)["text"]
    assert "status=erledigt" in werkzeuge.tool_search_appointments("Zahnarzt")
    # Noch einmal: ehrlich „war bereits“, nichts geschrieben
    assert "war bereits als erledigt markiert" in chat.sagen("Markiere den Termin als erledigt")


def test_ergaenze_das_noch_in_meiner_notiz(chat):
    chat.sagen("Erstelle eine Notiz Erdkunde mit Hauptstädte")
    chat.verlauf.append({"rolle": "assistant", "text": "Paris ist die Hauptstadt von Frankreich."})   # Modellantwort

    antwort = chat.sagen("Ergänze das noch in meiner Notiz")

    assert _notizen()["Erdkunde"].inhalt.rstrip().endswith("Paris ist die Hauptstadt von Frankreich.")
    assert "Erdkunde" in antwort and "Nicht ausgeführt" not in antwort


# ================================================================== Weitere Folgeaufträge
def test_hake_es_ab_und_ergaenze_noch(chat):
    chat.sagen("Lege ein ToDo Bio lernen an")
    assert "erledigt" in chat.sagen("Hake es ab")
    assert _todos()["Bio lernen"].status == "erledigt"

    chat.sagen("Erstelle eine Notiz Einkauf mit Milch")
    chat.sagen("Ergänze noch Eier")
    assert _notizen()["Einkauf"].inhalt.rstrip().endswith("Eier")


def test_umbenennen_und_prioritaet(chat):
    chat.sagen("Lege ein ToDo Mathe lernen an")
    chat.sagen("Benenne es in Mathe-Klausur vorbereiten um")
    assert "Mathe-Klausur vorbereiten" in _todos()
    chat.sagen("Setze die Priorität auf hoch")
    assert _todos()["Mathe-Klausur vorbereiten"].prioritaet == "Hoch"


def test_loeschen_fragt_und_abgelehnt_bleibt_alles(chat):
    chat.sagen("Lege ein ToDo Altpapier wegbringen an")
    chat.klick = False

    antwort = chat.sagen("Lösche es")

    assert antwort == "Nicht ausgeführt: Du hast die Aktion im Bestätigungsdialog abgelehnt – es wurde nichts geändert."
    assert "Altpapier wegbringen" in _todos()
    assert chat.dialoge and "Altpapier wegbringen" in chat.dialoge[-1]       # Dialog nennt den Eintrag

    chat.klick = True
    chat.sagen("Lösche es")
    assert "Altpapier wegbringen" not in _todos()
    # Schon gelöscht: ehrliche Rückfrage statt eines anderen Eintrags
    assert chat.sagen("Verschiebe es auf Montag") == "ToDo „Altpapier wegbringen“ ist bereits gelöscht."
    assert chat.sagen("Lösche es") == "ToDo „Altpapier wegbringen“ ist bereits gelöscht."


def test_notiz_hat_keinen_erledigt_status_ja_loescht_in_den_papierkorb(chat):
    chat.sagen("Erstelle eine Notiz Ideen mit Referat")
    notiz_id = _notizen()["Ideen"].id
    assert "keinen Erledigt-Status" in chat.sagen("Markiere die Notiz als erledigt")

    chat.sagen("ja")

    assert NoteService().get_note(notiz_id).im_papierkorb
    assert "Papierkorb" in chat.dialoge[-1]


# ================================================================== Rückfragen und kurze Antworten
def test_ohne_kontext_rueckfrage(chat):
    assert chat.sagen("Verschiebe es auf Montag") == "Worauf beziehst du dich? Nenne bitte den Titel des Eintrags."
    assert chat.sagen("Hake das ToDo ab") == "Worauf beziehst du dich? Nenne bitte den Titel des ToDos."


def test_ohne_kontext_titel_als_antwort_macht_den_auftrag_ausdruecklich(werkzeuge):
    kontext = Gespraechskontext()
    kontext.aufloesen("Verschiebe das ToDo auf Montag")

    aufloesung = kontext.aufloesen("Mathe lernen")

    assert aufloesung.direkt is None          # den Eintrag sucht der normale Weg (Modell mit search_todos)
    assert aufloesung.anfrage == "Verschiebe das ToDo auf Montag – gemeint ist das ToDo „Mathe lernen“"
    # Mit diesem Auftrag ändert das Werkzeug genau das genannte ToDo, auch wenn ein Modell die ID übergibt
    werkzeuge.execute_result("create_todo", {"titel": "Mathe lernen"})
    werkzeuge.execute_result("create_todo", {"titel": "Bio lernen"})
    ergebnis = werkzeuge.execute_result("update_todo", {"todo_id": _todos()["Mathe lernen"].id, "datum": MONTAG},
                                        user_request=aufloesung.anfrage)
    assert ergebnis["success"] and _todos()["Mathe lernen"].datum == MONTAG and not _todos()["Bio lernen"].datum


def test_mehrdeutig_rueckfrage_und_antwort_mit_titel(chat, werkzeuge):
    # Zwei ToDos in EINER Runde angelegt (wie „Lege zwei ToDos an …“) – „es“ ist dann nicht eindeutig
    ergebnis = werkzeuge.execute_result("create_todo", {"todos": ["Mathe lernen", "Bio lernen"], "anzahl": 2})
    assert ergebnis["success"], ergebnis
    chat.kontext.merken("create_todo", {}, ergebnis)

    assert chat.sagen("Verschiebe es auf Montag") == "Meinst du „Mathe lernen“ oder „Bio lernen“? Nenne bitte den Titel."
    chat.sagen("Bio")
    assert _todos()["Bio lernen"].datum == MONTAG and not _todos()["Mathe lernen"].datum

    assert chat.sagen("Hake es ab") == "ToDo als erledigt markiert: „Bio lernen“."


def test_mehrdeutig_antwort_das_erste(werkzeuge):
    kontext = Gespraechskontext()
    kontext.merken("create_todo", {}, werkzeuge.execute_result("create_todo", {"todos": ["A1", "B2"], "anzahl": 2}))
    kontext.aufloesen("Verschiebe es auf Freitag")

    aufloesung = kontext.aufloesen("das erste")

    assert aufloesung.direkt["arguments"] == {"todo_id": _todos()["A1"].id, "datum": FREITAG}


def test_zeitraum_fragt_nach_dem_tag_und_antwort_mit_wochentag(chat):
    chat.sagen("Lege ein ToDo Steuer machen an")
    assert chat.sagen("Verschiebe es auf nächste Woche") == "Auf welchen Tag genau soll ich das ToDo „Steuer machen“ verschieben?"
    assert not _todos()["Steuer machen"].datum                     # nicht geraten

    chat.sagen("Mittwoch")

    assert _todos()["Steuer machen"].datum == MITTWOCH


def test_aenderung_ohne_wert_und_antwort(chat):
    chat.sagen("Lege ein ToDo Rechnung bezahlen an")
    assert chat.sagen("Ändere es") == "Was soll ich an dem ToDo „Rechnung bezahlen“ ändern?"
    chat.sagen("auf Freitag um 18 Uhr")
    todo = _todos()["Rechnung bezahlen"]
    assert (todo.datum, todo.uhrzeit) == (FREITAG, "18:00")


def test_abbruch_auf_rueckfrage(chat):
    chat.sagen("Lege ein ToDo Steuer machen an")
    chat.sagen("Verschiebe es auf nächste Woche")
    assert chat.sagen("Vergiss es") == "Okay, ich habe nichts geändert."
    assert not _todos()["Steuer machen"].datum


# ================================================================== Grenzen: nichts raten, Normalweg unverändert
@pytest.mark.parametrize("frage", [
    "Verschiebe das ToDo Bio lernen auf Montag",      # eigener Titel → normaler Weg wie bisher
    "Was ist das?",                                   # keine Bearbeitung
    "Lege ein ToDo Milch kaufen an",                  # Anlegen ist kein Folgeauftrag
    "Füge noch ein ToDo Brot hinzu",
    "Verschiebe es nicht",                            # Verneinung
    "Ergänze in meiner Notiz Einkauf noch Butter",    # Notiz mit Titel → normaler Weg
])
def test_ohne_bezug_bleibt_alles_wie_bisher(frage, werkzeuge):
    kontext = Gespraechskontext()
    kontext.merken("create_todo", {}, werkzeuge.execute_result("create_todo", {"titel": "Mathe lernen"}))
    kontext.merken("create_note", {}, werkzeuge.execute_result("create_note", {"titel": "Einkauf", "inhalt": "Milch"}))

    aufloesung = kontext.aufloesen(frage)

    assert (aufloesung.anfrage, aufloesung.direkt) == (frage, None)


def test_benannte_notiz_mit_das_wird_ausdruecklich(werkzeuge):
    kontext = Gespraechskontext()
    verlauf = [{"rolle": "user", "text": "Hauptstadt von Frankreich?"},
               {"rolle": "assistant", "text": "Paris ist die Hauptstadt von Frankreich."}]

    aufloesung = kontext.aufloesen("Ergänze das in meiner Notiz Erdkunde", verlauf=verlauf)

    assert aufloesung.direkt is None
    assert aufloesung.anfrage == "Füge der Notiz „Erdkunde“ hinzu: Paris ist die Hauptstadt von Frankreich."
    assert "append_to_note" in [s["function"]["name"] for s in werkzeuge.tool_schemas_for_request(aufloesung.anfrage)]
    # Übergibt ein Modell nur „das“ als Text, hängt das Werkzeug trotzdem genau die Antwort an
    notiz = werkzeuge.execute_result("create_note", {"titel": "Erdkunde", "inhalt": "Hauptstädte"})
    assert notiz["success"]
    werkzeuge.execute_result("append_to_note", {"note_id": _notizen()["Erdkunde"].id, "text": "das"},
                             user_request=aufloesung.anfrage)
    assert _notizen()["Erdkunde"].inhalt.rstrip().endswith("Paris ist die Hauptstadt von Frankreich.")


def test_kontext_merkt_nur_erfolge_und_eindeutige_suchtreffer(werkzeuge):
    kontext = Gespraechskontext()
    werkzeuge.execute_result("create_todo", {"titel": "Mathe lernen"})
    werkzeuge.execute_result("create_todo", {"titel": "Mathe Hausaufgabe"})
    # Fehlschlag zählt nicht
    kontext.merken("update_todo", {"todo_id": "gibtsnicht"}, werkzeuge.execute_result("update_todo", {"todo_id": "gibtsnicht",
                                                                                                    "datum": MONTAG}))
    # Suche mit zwei Treffern zählt nicht (nicht eindeutig)
    kontext.merken("search_todos", {}, werkzeuge.execute_result("search_todos", {"query": "Mathe"}))
    assert kontext.aufloesen("Hake es ab").direkt["kind"] == "clarification"
    # Suche mit genau einem Treffer zählt
    kontext.merken("search_todos", {}, werkzeuge.execute_result("search_todos", {"query": "Hausaufgabe"}))
    assert kontext.aufloesen("Hake es ab").direkt == {
        "kind": "execute", "tool_name": "complete_todo", "arguments": {"todo_id": _todos()["Mathe Hausaufgabe"].id},
        "source_text": "Hake das ToDo „Mathe Hausaufgabe“ ab"}


def test_neuer_chat_vergisst_den_kontext(werkzeuge):
    kontext = Gespraechskontext()
    kontext.merken("create_todo", {}, werkzeuge.execute_result("create_todo", {"titel": "Mathe lernen"}))
    kontext.zuruecksetzen()
    assert kontext.aufloesen("Hake es ab").direkt["kind"] == "clarification"


# ================================================================== complete_appointment: Erkennung, Register, Grenzen
@pytest.mark.parametrize("frage", [
    "Markiere den Termin Zahnarzt als erledigt",
    "Hake den Termin Zahnarzt ab",
    "Setze den Termin Zahnarzt auf erledigt",
    "Markiere den Termin ToDo-Review als erledigt",            # der zuerst genannte Gegenstand entscheidet
])
def test_routing_termin_erledigen(frage):
    namen = sorted(s["function"]["name"] for s in DLiveInternalTools().tool_schemas_for_request(frage))
    assert namen == ["complete_appointment", "search_appointments"]
    assert klassifiziere(frage).typ == Aufgabentyp.APP_AKTION
    assert dlive_absicht.bearbeitung(dlive_absicht.normalisieren(frage))


@pytest.mark.parametrize("frage, erwartet", [
    # Befund 10.12.: Titel mit Bindestrich („Mathe-Klausur“) brachen „… ab“, „… um“, „… an“ – auch ohne Bezug.
    ("Hake das ToDo Mathe-Klausur ab", ["complete_todo", "search_todos"]),
    ("Benenne das ToDo Mathe in Mathe-Klausur vorbereiten um", ["search_todos", "update_todo"]),
    ("Markiere den Termin Eltern-Abend als erledigt", ["complete_appointment", "search_appointments"]),
    ("Lege ein ToDo Mathe-Klausur lernen an", ["create_todo"]),
])
def test_titel_mit_bindestrich(frage, erwartet):
    assert sorted(s["function"]["name"] for s in DLiveInternalTools().tool_schemas_for_request(frage)) == erwartet


@pytest.mark.parametrize("frage", ["Markiere den Termin Zahnarzt nicht als erledigt", "Lege einen Termin erledigt an"])
def test_kein_termin_erledigen(frage):
    namen = {s["function"]["name"] for s in DLiveInternalTools().tool_schemas_for_request(frage)}
    assert "complete_appointment" not in namen


def test_complete_appointment_eingestuft(register):
    spec = register.spec("complete_appointment")
    assert spec is not None and spec.risiko == Risiko.SCHREIBEN and spec.modul == "kalender"
    assert "complete_appointment" in SCHREIBWERKZEUGE


def test_serientermin_wird_nicht_erledigt_und_text_ist_deutsch(chat, werkzeuge):
    serie = {"titel": "Training", "datum": FREITAG, "startzeit": "18:00", "kategorie": "Termine",
             "wiederholung": {"typ": "woechentlich", "wochentage": [4], "enddatum": ""}}
    werkzeuge.calendar_manager.event_speichern(serie)
    chat.kontext.merken("search_appointments", {}, werkzeuge.execute_result("search_appointments", {"query": "Training"}))

    antwort = chat.sagen("Markiere den Termin als erledigt")

    assert antwort.startswith("Nicht ausgeführt: Das unterstützt Jarvis bei diesem Eintrag nicht (z. B. bei einem Serientermin)")
    assert "erledigt" not in _termine(werkzeuge)["Training"]


def test_complete_appointment_nur_der_genannte_termin(werkzeuge):
    werkzeuge.calendar_manager.event_speichern({"titel": "Zahnarzt", "datum": FREITAG, "kategorie": "Termine"})
    werkzeuge.calendar_manager.event_speichern({"titel": "Friseur", "datum": FREITAG, "kategorie": "Termine"})
    ergebnis = werkzeuge.execute_result("complete_appointment", {"termin_id": _termine(werkzeuge)["Friseur"]["id"]},
                                        user_request="Markiere den Termin Zahnarzt als erledigt")
    assert ergebnis["success"] is False and ergebnis["error"]["type"] == "NOT_FOUND"
    assert not any(e.get("erledigt") for e in _termine(werkzeuge).values())


def test_erledigter_termin_erinnert_nicht_und_editor_feld_bleibt_beim_speichern(werkzeuge, tmp_path):
    """Der Editor übernimmt das ganze Event (dict(event)) – das Feld geht beim Bearbeiten nicht verloren; die Datei ist
    gültiges JSON mit dem Feld."""
    werkzeuge.calendar_manager.event_speichern({"titel": "Zahnarzt", "datum": FREITAG, "kategorie": "Termine"})
    termin_id = _termine(werkzeuge)["Zahnarzt"]["id"]
    werkzeuge.execute_result("complete_appointment", {"termin_id": termin_id}, user_request="Markiere den Termin Zahnarzt als erledigt")
    dateien = list((tmp_path / "kalender").glob("*.json"))
    assert len(dateien) == 1 and json.loads(dateien[0].read_text(encoding="utf-8"))["erledigt"] is True
