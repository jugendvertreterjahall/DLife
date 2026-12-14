"""E20 P2.1 – Denk-Modelle (J10, F20 Option b), 01.12.2026.

Vorher: DLive sendete nie ``think`` und verwarf die Denkphase; bei Denk-Modellen (Qwen3.5, gemma4:12b, deepseek-r1)
verbrauchten die Denk-Token das ganze ``num_predict`` → leere Antwort (``done_reason = length``), die Korrekturrunde
wiederholte dieselbe Anfrage mit derselben Grenze (live 18.11.: Qwen3.5 Faktenaufgabe zweimal leer, 256 s; 01.12.:
erste Antwort leer, erst die Korrekturrunde lieferte Text, 156 s).
Jetzt: Reserve für Denk-Modelle in ``inferenz_optionen``; bleibt die Antwort trotzdem leer, fragt
``LocalAIManager.answer`` GENAU EINMAL ohne Denkphase (``think: false``) und meldet das als Hinweis.
Nachweisart: Logik und Attrappen (Fake-Ollama-Client, Fake-Modell); live getrennt (Handoff §9.17.3).
"""
from __future__ import annotations

import json
import queue
import threading
from types import SimpleNamespace

import pytest

from KI_Module.ki_manager import LocalAIManager
from src.application.services.coding_agent_session import CodingAgentSession
from src.application.services.todo_service import ToDoDTO, ToDoService
from src.infrastructure.ai.agentensteuerung import (
    DENK_RESERVE,
    DENKHINWEIS,
    Antwortteil,
    direkt_beantworten,
    grenzen_fuer,
    inferenz_optionen,
    unterstuetzt_denken,
)
from src.infrastructure.ai.aufgaben_klassifikation import klassifiziere
from src.infrastructure.ai.dlive_tools import DLiveInternalTools
from src.infrastructure.ai.model_registry import ModelRecord
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.ollama_client import OllamaClient
from src.infrastructure.database.repository import DatabaseManager

DENKER = ModelRecord("Qwen3.5:latest", context_length=262144, ollama_capabilities=("completion", "vision", "tools", "thinking"))
NORMAL = ModelRecord("llama3.2:latest", context_length=131072, ollama_capabilities=("completion", "tools"))
UNBEKANNT = ModelRecord("alt:latest", context_length=8192)


# ================================================================== Erkennung und Budget
def test_unterstuetzt_denken_aus_den_ollama_faehigkeiten():
    assert unterstuetzt_denken(DENKER) is True
    assert unterstuetzt_denken(NORMAL) is False
    assert unterstuetzt_denken(UNBEKANNT) is None and unterstuetzt_denken(None) is None


@pytest.mark.parametrize("modell, aufwand, lang, erwartet", [
    (NORMAL, EffortLevel.NORMAL, False, 4096),
    (DENKER, EffortLevel.NORMAL, False, 4096 + DENK_RESERVE),          # 8192 = num_ctx 16384 // 2
    (DENKER, EffortLevel.NORMAL, True, 8192),                          # 6144 + Reserve, begrenzt auf num_ctx // 2
    (DENKER, EffortLevel.QUICK, False, 4096),                          # 2048 + Reserve, begrenzt auf 8192 // 2
    (DENKER, EffortLevel.EXPENSIVE, False, 8192 + DENK_RESERVE),       # 12288 < 32768 // 2
    (UNBEKANNT, EffortLevel.NORMAL, False, 4096),                      # Fähigkeiten unbekannt: keine Reserve
])
def test_denk_reserve_erhoeht_nur_die_obergrenze_und_bleibt_im_kontext(modell, aufwand, lang, erwartet):
    optionen = inferenz_optionen(modell, aufwand, lange_antwort=lang)
    assert optionen["num_predict"] == erwartet
    assert optionen["num_predict"] <= optionen["num_ctx"] // 2


# ================================================================== Ollama-Client
class _Antwort:
    def __init__(self, payload=None, zeilen=()):
        self.payload, self.zeilen, self.closed = payload or {}, list(zeilen), False

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload

    def iter_lines(self, decode_unicode=True):
        yield from self.zeilen

    def close(self):
        self.closed = True


class _Sitzung:
    trust_env = True

    def __init__(self, antwort):
        self.antwort, self.gesendet = antwort, None

    def request(self, method, url, **kwargs):
        self.gesendet = kwargs["json"]
        return self.antwort

    def post(self, url, **kwargs):
        self.gesendet = kwargs["json"]
        return self.antwort


def test_client_sendet_think_nur_wenn_gesetzt_und_gibt_nie_den_denktext_weiter():
    client = OllamaClient()
    client.session = _Sitzung(_Antwort({"message": {"content": "ok", "thinking": "geheim"}, "done_reason": "stop"}))
    ergebnis = client.chat("Qwen3.5:latest", [{"role": "user", "content": "x"}])
    assert "think" not in client.session.gesendet
    assert ergebnis["message"] == {"content": "ok"} and ergebnis["denk_zeichen"] == len("geheim")
    client.session = _Sitzung(_Antwort({"message": {"content": "ok"}}))
    client.chat("Qwen3.5:latest", [{"role": "user", "content": "x"}], think=False)
    assert client.session.gesendet["think"] is False


def test_stream_zaehlt_die_denkphase_ohne_sie_in_den_antworttext_zu_mischen():
    zeilen = [json.dumps({"message": {"thinking": "Erst überlegen "}, "done": False}),
              json.dumps({"message": {"thinking": "… fertig."}, "done": False}),
              json.dumps({"message": {"content": "Antwort"}, "done": False}),
              json.dumps({"message": {}, "done": True, "done_reason": "stop", "eval_count": 42})]
    client = OllamaClient()
    client.session = _Sitzung(_Antwort(zeilen=zeilen))
    tokens = []
    ergebnis = client.chat("Qwen3.5:latest", [{"role": "user", "content": "x"}], stream=True, on_token=tokens.append)
    assert ergebnis["message"]["content"] == "Antwort" and tokens == ["Antwort"]
    assert ergebnis["denk_zeichen"] == len("Erst überlegen … fertig.") and "thinking" not in ergebnis["message"]


# ================================================================== LocalAIManager.answer: Rückfall ohne Denkphase
LEER_AM_LIMIT = {"message": {"content": "", "tool_calls": []}, "done_reason": "length", "eval_count": 8192, "denk_zeichen": 30000}


class _Client:
    def __init__(self, *antworten):
        self.antworten, self.aufrufe = list(antworten), []

    def chat(self, model, messages, **kwargs):
        self.aufrufe.append(kwargs)
        return self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]


def _laufzeit(modell, client):
    manager = object.__new__(LocalAIManager)
    manager._lock = threading.RLock()
    manager.registry = SimpleNamespace(models=(modell,), get=lambda name: modell)
    manager.router = SimpleNamespace(route=lambda role, effort, **kw: SimpleNamespace(model=modell.name))
    manager.client = client
    return manager


def _manager(modell, client, abbruch=None, **zusatz):
    return _laufzeit(modell, client).answer("Nenne die Jahreszahl des Kommunistischen Manifests.", cancel_event=abbruch,
                                            **zusatz)


def test_leere_antwort_am_limit_wird_genau_einmal_ohne_denkphase_wiederholt():
    client = _Client(LEER_AM_LIMIT, {"message": {"content": "1848"}, "done_reason": "stop"})
    antwort = _manager(DENKER, client)
    assert antwort.text == "1848" and antwort.denken_wiederholt is True
    assert [a.get("think", "nicht gesendet") for a in client.aufrufe] == ["nicht gesendet", False]
    assert all(a["options"]["num_predict"] == 4096 + DENK_RESERVE for a in client.aufrufe)
    assert antwort.denk_zeichen == 30000 and antwort.ausgabe_token == 8192      # Messgrößen des ersten Aufrufs


def test_auch_die_wiederholung_leer_dann_keine_weitere_schleife():
    client = _Client(LEER_AM_LIMIT, {"message": {"content": ""}, "done_reason": "length"})
    antwort = _manager(DENKER, client)
    assert len(client.aufrufe) == 2 and antwort.text == "" and antwort.denken_wiederholt is True


@pytest.mark.parametrize("modell, erste", [
    (DENKER, {"message": {"content": "1848"}, "done_reason": "stop"}),                       # Antwort vorhanden
    (NORMAL, {"message": {"content": ""}, "done_reason": "length"}),                         # kein Denk-Modell
    (UNBEKANNT, {"message": {"content": ""}, "done_reason": "length"}),                      # Fähigkeit unbekannt
    (DENKER, {"message": {"content": ""}, "done_reason": "stop"}),                           # leer, aber nicht am Limit
    (DENKER, {"message": {"content": "", "tool_calls": [{"function": {"name": "x", "arguments": {}}}]},
              "done_reason": "length"}),                                                   # Werkzeugaufruf statt Text
])
def test_kein_rueckfall_ausserhalb_des_genauen_falls(modell, erste):
    client = _Client(erste)
    antwort = _manager(modell, client)
    assert len(client.aufrufe) == 1 and antwort.denken_wiederholt is False
    assert "think" not in client.aufrufe[0]


def test_kein_rueckfall_nach_abbruch_durch_den_nutzer():
    abbruch = threading.Event()
    abbruch.set()
    client = _Client(LEER_AM_LIMIT)
    antwort = _manager(DENKER, client, abbruch)
    assert len(client.aufrufe) == 1 and antwort.denken_wiederholt is False


# ================================================================== Hinweis sichtbar (Direktpfad und Werkzeugschleife)
def test_direkt_beantworten_uebernimmt_den_hinweis_genau_einmal():
    profil = klassifiziere("Erkläre mir die soziale Frage während der Industrialisierung.")
    teile = iter([Antwortteil("Teil 1", "length", "m", hinweis=DENKHINWEIS), Antwortteil("Teil 2", "stop", "m", hinweis=DENKHINWEIS)])
    ergebnis = direkt_beantworten(lambda prompt, zusatz: next(teile), "Erkläre mir die soziale Frage.", profil,
                                  grenzen_fuer(EffortLevel.NORMAL))
    assert ergebnis.hinweise.count(DENKHINWEIS) == 1 and "Teil 1" in ergebnis.text and "Teil 2" in ergebnis.text


def _sitzung(runtime):
    session = object.__new__(CodingAgentSession)
    session.registry = SimpleNamespace(models=("fake",))
    session.runtime = runtime
    session.messages = queue.Queue()
    session._approval_lock = threading.Lock()
    session._pending_approvals = {}
    session.pending_direct_action = None
    return session


def _abschluss(session, frage, executor, effort=EffortLevel.NORMAL):
    session._run_chat(frage, effort, "fake", [], executor, threading.Event())
    nachrichten = []
    while not session.messages.empty():
        nachrichten.append(session.messages.get_nowait())
    return next(n.payload for n in nachrichten if n.kind == "chat_completed")


class _Skript:
    def __init__(self, *antworten):
        self.antworten = list(antworten)

    def answer(self, question, **kwargs):
        return self.antworten.pop(0) if len(self.antworten) > 1 else self.antworten[0]


def _ki(text="", calls=(), wiederholt=False):
    calls = list(calls)
    return SimpleNamespace(text=text, model="fake", tool_calls=tuple(calls), abbruchgrund=None, denken_wiederholt=wiederholt,
                           assistant_message={"role": "assistant", "content": text, "tool_calls": calls} if calls else None)


def test_chat_ohne_werkzeuge_zeigt_den_hinweis():
    # E26 P2.3: Bei NORMAL startet eine Wissensfrage ohne Denkphase (kein Rückfall möglich) – der Hinweis wird daher
    # dort geprüft, wo die Denkphase bleibt (EXPENSIVE).
    frage = "Nenne die Jahreszahl des Kommunistischen Manifests."
    executor = SimpleNamespace(tool_schemas=[], direct_intent=None)
    abschluss = _abschluss(_sitzung(_Skript(_ki("Das Manifest erschien 1848.", wiederholt=True))), frage, executor,
                           EffortLevel.EXPENSIVE)
    assert abschluss["status"] == "completed" and DENKHINWEIS in abschluss.get("hinweise", [])


@pytest.fixture
def datenordner(tmp_path, monkeypatch):
    import config.settings as settings

    monkeypatch.setattr(settings, "DATA_PFAD", tmp_path)
    DatabaseManager.reset()
    yield tmp_path
    DatabaseManager.reset()


def test_chat_mit_werkzeugen_zeigt_den_hinweis(datenordner):
    bio = ToDoService().add_todo(ToDoDTO(titel="Bio lernen"))
    frage = "Hake das ToDo Bio lernen ab"
    werkzeuge = DLiveInternalTools()

    def executor(name, argumente):
        return werkzeuge.execute_result(name, argumente, user_request=frage)
    executor.tool_schemas = werkzeuge.tool_schemas_for_request(frage)
    executor.direct_intent = None
    aufruf = {"id": "c1", "type": "function", "function": {"name": "complete_todo", "arguments": {"todo_id": bio}}}
    abschluss = _abschluss(_sitzung(_Skript(_ki(calls=[aufruf], wiederholt=True))), frage, executor)
    assert abschluss["status"] == "completed" and abschluss.get("hinweise", []).count(DENKHINWEIS) == 1


# ================================================================== P2.1a/b (02.12.): je Chat-Lauf höchstens ein Rückfall
def test_answer_mit_think_false_fragt_ohne_denkphase_und_ohne_weiteren_rueckfall():
    client = _Client(LEER_AM_LIMIT)
    antwort = _manager(DENKER, client, think=False)
    assert [a.get("think", "nicht gesendet") for a in client.aufrufe] == [False]
    assert antwort.denken_wiederholt is False and antwort.ohne_denkphase is True


class _Protokoll:
    """Fake-Ollama-Client: zählt die gesendeten ``think``-Werte; ``antworten(n)`` liefert die n-te Antwort."""

    def __init__(self, antworten):
        self.antworten, self.think = antworten, []

    def chat(self, model, messages, **kwargs):
        self.think.append(kwargs.get("think", "-"))
        return self.antworten(len(self.think))


def _chatlauf(modell, antworten, frage, executor=None, effort=EffortLevel.NORMAL):
    client = _Protokoll(antworten)
    sitzung = _sitzung(_laufzeit(modell, client))
    sitzung.registry = SimpleNamespace(models=(modell.name,), get=lambda name: modell)
    ausfuehrer = executor or SimpleNamespace(tool_schemas=[], direct_intent=None)
    sitzung._run_chat(frage, effort, modell.name, [], ausfuehrer, threading.Event())
    return client.think, next(m.payload for m in list(sitzung.messages.queue) if m.kind == "chat_completed")


FRAGE = "In welchem Jahr erschien das Kommunistische Manifest?"
# E26 P2.3: Wissensfragen starten bei QUICK/NORMAL ohne Denkphase. Der Rückfall-Mechanismus (P2.1) wird deshalb mit
# EXPENSIVE geprüft, wo die Denkphase bleibt; die neue Vorgabe prüft tests/test_denkphase_je_aufgabe.py.
GRUENDLICH = EffortLevel.EXPENSIVE
TEXT_1848 = {"message": {"content": "1848."}, "done_reason": "stop", "eval_count": 3}


def test_ganzer_chatpfad_dauerhaft_leer_ein_rueckfall_danach_ohne_denkphase_ehrlich_failed():
    """Fall A: vorher (P2.1) vier Aufrufe – Standard, false, Standard, false. Jetzt: Korrekturrunde ohne Denkphase."""
    think, ende = _chatlauf(DENKER, lambda n: LEER_AM_LIMIT, FRAGE, effort=GRUENDLICH)
    assert think == ["-", False, False]
    assert ende["status"] == "failed" and [f["type"] for f in ende["errors"]] == ["TASK_NOT_FULFILLED"]
    assert ende["answer"].startswith("Jarvis hat keine verwertbare Antwort geliefert.")
    assert ende["hinweise"].count(DENKHINWEIS) == 1
    anfragen = ende["denkphase"]["modellanfragen"]
    assert ende["denkphase"]["rueckfall"] is True and [a["rueckfall"] for a in anfragen] == [True, False]
    assert [a["ohne_denkphase"] for a in anfragen] == [False, True] and anfragen[0]["denk_zeichen"] == 30000


def test_ganzer_chatpfad_erster_aufruf_leer_rueckfall_liefert_text():
    """Fall B."""
    think, ende = _chatlauf(DENKER, lambda n: LEER_AM_LIMIT if n == 1 else TEXT_1848, FRAGE, effort=GRUENDLICH)
    assert think == ["-", False] and ende["status"] == "completed" and ende["answer"] == "1848."
    assert ende["hinweise"] == [DENKHINWEIS]
    assert ende["denkphase"]["modellanfragen"] == [{"ausgabe_token": 8192, "denk_zeichen": 30000, "rueckfall": True,
                                                    "rueckfall_ausgabe_token": 3, "ohne_denkphase": False}]


def test_ganzer_chatpfad_nicht_denkmodell_unveraendert_ohne_denkphase_angaben():
    """Fall C: wie vor P2 – zwei Aufrufe (Antwort + Korrekturrunde), nie ``think``, kein Hinweis, keine Messgrößen.
    Seit E26 P2.3 bei NORMAL besonders wichtig: Die Vorgabe „ohne Denkphase“ erreicht Nicht-Denk-Modelle nicht."""
    think, ende = _chatlauf(NORMAL, lambda n: {"message": {"content": ""}, "done_reason": "length"}, FRAGE)
    assert think == ["-", "-"] and ende["status"] == "failed"
    assert DENKHINWEIS not in ende.get("hinweise", []) and "denkphase" not in ende


def test_ganzer_chatpfad_ohne_rueckfall_meldet_nur_die_messgroessen():
    think, ende = _chatlauf(DENKER, lambda n: {**TEXT_1848, "eval_count": 2500, "denk_zeichen": 9000}, FRAGE,
                            effort=GRUENDLICH)
    assert think == ["-"] and ende["status"] == "completed" and DENKHINWEIS not in ende.get("hinweise", [])
    assert ende["denkphase"] == {"rueckfall": False, "modellanfragen": [
        {"ausgabe_token": 2500, "denk_zeichen": 9000, "rueckfall": False, "rueckfall_ausgabe_token": None,
         "ohne_denkphase": False}]}


def test_werkzeugschleife_nach_rueckfall_alle_weiteren_runden_ohne_denkphase(datenordner):
    bio = ToDoService().add_todo(ToDoDTO(titel="Bio lernen"))
    frage = "Hake das ToDo Bio lernen ab"
    werkzeuge = DLiveInternalTools()

    def executor(name, argumente):
        return werkzeuge.execute_result(name, argumente, user_request=frage)
    executor.tool_schemas = werkzeuge.tool_schemas_for_request(frage)
    executor.direct_intent = None

    def aufruf(name, argumente):
        return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": argumente}}]},
                "done_reason": "stop"}
    folge = {1: LEER_AM_LIMIT, 2: aufruf("search_todos", {"query": "Bio lernen"}), 3: aufruf("complete_todo", {"todo_id": bio})}
    think, ende = _chatlauf(DENKER, lambda n: folge[n], frage, executor)
    assert think == ["-", False, False]                      # Runde 2 (nach dem Rückfall) ohne Denkphase
    assert ende["status"] == "completed" and ende["hinweise"].count(DENKHINWEIS) == 1
    assert ToDoService().get_all_todos(status="aktiv") == []
