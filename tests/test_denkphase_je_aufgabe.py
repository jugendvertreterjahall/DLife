"""E26 P2.3–P2.5 – Denkphase je Aufgabentyp und EINE Rückfall-Regel für Chat, Coding-Orchestrator und Benchmark.

P2.3 (Entscheidung aus der einmaligen P2.2-Auswertung, 08.12.2026): Wissens- und Erklärfragen starten bei QUICK/NORMAL
ohne Denkphase (gemessen rund 7× schneller, Qualität innerhalb der eingefrorenen Grenzen); Werkzeugaufgaben, höhere
Aufwandsstufen und nicht gemessene Typen bleiben unverändert. ``think`` erreicht nur Denk-Modelle.
P2.5: Der Coding-Orchestrator rief ``client.chat`` an sechs Stellen direkt auf – ohne den Rückfall des Chats
(leere Antwort → Standardplan, leeres Review, „keine Textantwort“). Jetzt laufen alle Aufrufe über ``_chat`` mit
derselben Regel ``denkphase_erschoepft``; der Benchmark nutzt sie ebenfalls.
Nachweisart: Logik und Attrappen (Fake-Ollama-Client, Fake-Modelle); live getrennt (Handoff §9.17/§9.18).
"""
from __future__ import annotations

import inspect
import json
import queue
import threading
from types import SimpleNamespace

import pytest

from KI_Module.ki_manager import LocalAIManager
from src.application.services.coding_agent_session import CodingAgentSession
from src.infrastructure.ai import coding_orchestrator
from src.infrastructure.ai.agentensteuerung import (
    DENKHINWEIS,
    denkphase_erschoepft,
    denkphase_vorgabe,
)
from src.infrastructure.ai.aufgaben_klassifikation import Aufgabentyp, klassifiziere
from src.infrastructure.ai.coding_orchestrator import CodingOrchestrator
from src.infrastructure.ai.model_benchmark import ModelBenchmarkRunner
from src.infrastructure.ai.model_registry import ModelRecord
from src.infrastructure.ai.model_router import AgentRole, EffortLevel, ModelProfileStore

DENKER = ModelRecord("Qwen3.5:latest", context_length=262144, ollama_capabilities=("completion", "tools", "thinking"))
NORMAL = ModelRecord("llama3.2:latest", context_length=131072, ollama_capabilities=("completion", "tools"))
LEER_AM_LIMIT = {"message": {"content": "", "tool_calls": []}, "done_reason": "length", "eval_count": 8192, "denk_zeichen": 30000}
TEXT = {"message": {"content": "Das Kommunistische Manifest erschien 1848."}, "done_reason": "stop", "eval_count": 12}

WISSEN = "In welchem Jahr erschien das Kommunistische Manifest?"
ERKLAEREN = "Erkläre mir die soziale Frage während der Industrialisierung."


class _Client:
    """Fake-Ollama-Client: protokolliert ``think`` je Aufruf ("-" = nicht gesendet); ``antworten(n)`` = n-te Antwort."""

    def __init__(self, antworten):
        self.antworten, self.think = antworten, []

    def chat(self, model, messages, **kwargs):
        self.think.append(kwargs.get("think", "-"))
        return self.antworten(len(self.think))

    def loaded_models(self):
        return []

    def cancel_current_request(self):
        pass


# ================================================================== die gemeinsame Rückfall-Regel
@pytest.mark.parametrize("antwort, denkmodell, think, abgebrochen, erwartet", [
    (LEER_AM_LIMIT, True, None, False, True),                                                       # genau der Fall
    ({"message": {"content": "1848"}, "done_reason": "length"}, True, None, False, False),           # Text vorhanden
    ({"message": {"content": "", "tool_calls": [{"function": {"name": "x"}}]}, "done_reason": "length"},
     True, None, False, False),                                                                     # Werkzeugaufruf
    ({"message": {"content": ""}, "done_reason": "stop"}, True, None, False, False),                 # nicht am Limit
    (LEER_AM_LIMIT, False, None, False, False),                                                     # kein Denk-Modell
    (LEER_AM_LIMIT, None, None, False, False),                                                      # Fähigkeit unbekannt
    (LEER_AM_LIMIT, True, False, False, False),                                                     # Denkphase schon aus
    (LEER_AM_LIMIT, True, None, True, False),                                                       # Nutzerabbruch
])
def test_gemeinsame_rueckfall_regel(antwort, denkmodell, think, abgebrochen, erwartet):
    assert denkphase_erschoepft(antwort, denkmodell=denkmodell, think=think, abgebrochen=abgebrochen) is erwartet


# ================================================================== P2.3: Vorgabe je Aufgabentyp (echter Klassifikator)
@pytest.mark.parametrize("frage, typ", [
    (WISSEN, Aufgabentyp.WISSENSFRAGE),
    (ERKLAEREN, Aufgabentyp.ERKLAERUNG_LERNEN),
    ("Hake das ToDo Einkaufen ab", Aufgabentyp.APP_AKTION),
    ("Welche ToDos habe ich?", Aufgabentyp.APP_ABFRAGE),
])
def test_vorgabe_nur_fuer_die_gemessenen_typen_und_nur_bei_quick_und_normal(frage, typ):
    profil = klassifiziere(frage)
    assert profil.typ is typ
    gemessen = typ in {Aufgabentyp.WISSENSFRAGE, Aufgabentyp.ERKLAERUNG_LERNEN}
    assert denkphase_vorgabe(profil.typ, EffortLevel.QUICK) is (False if gemessen else None)
    assert denkphase_vorgabe(profil.typ, EffortLevel.NORMAL) is (False if gemessen else None)
    assert denkphase_vorgabe(profil.typ, EffortLevel.EXPENSIVE) is None       # gründlich bleibt mit Denkphase
    assert denkphase_vorgabe(profil.typ, EffortLevel.MAXIMAL) is None


@pytest.mark.parametrize("typ", [t for t in Aufgabentyp if t not in {Aufgabentyp.WISSENSFRAGE, Aufgabentyp.ERKLAERUNG_LERNEN}])
def test_nicht_gemessene_typen_bleiben_unveraendert(typ):
    assert all(denkphase_vorgabe(typ, effort) is None for effort in EffortLevel)


# ================================================================== P2.3 im Chatpfad (Sitzung → LocalAIManager → Client)
def _laufzeit(modell, client):
    manager = object.__new__(LocalAIManager)
    manager._lock = threading.RLock()
    manager.registry = SimpleNamespace(models=(modell,), get=lambda name: modell)
    manager.router = SimpleNamespace(route=lambda role, effort, **kw: SimpleNamespace(model=modell.name))
    manager.client = client
    return manager


def _chatlauf(modell, antworten, frage, effort):
    client = _Client(antworten)
    sitzung = object.__new__(CodingAgentSession)
    sitzung.registry = SimpleNamespace(models=(modell.name,), get=lambda name: modell)
    sitzung.runtime = _laufzeit(modell, client)
    sitzung.messages = queue.Queue()
    sitzung._approval_lock = threading.Lock()
    sitzung._pending_approvals = {}
    sitzung.pending_direct_action = None
    sitzung._run_chat(frage, effort, modell.name, [], SimpleNamespace(tool_schemas=[], direct_intent=None), threading.Event())
    return client.think, next(m.payload for m in list(sitzung.messages.queue) if m.kind == "chat_completed")


@pytest.mark.parametrize("frage", [WISSEN, ERKLAEREN])
@pytest.mark.parametrize("effort", [EffortLevel.QUICK, EffortLevel.NORMAL])
def test_chat_fakten_und_erklaeren_starten_ohne_denkphase(frage, effort):
    think, ende = _chatlauf(DENKER, lambda n: TEXT, frage, effort)
    assert think and all(t is False for t in think)                  # schon der erste Aufruf, kein Rückfall nötig
    assert ende["status"] == "completed" and DENKHINWEIS not in ende.get("hinweise", [])
    anfragen = ende["denkphase"]["modellanfragen"]
    assert ende["denkphase"]["rueckfall"] is False and all(a["ohne_denkphase"] for a in anfragen)


def test_chat_gruendlich_behaelt_die_denkphase():
    think, ende = _chatlauf(DENKER, lambda n: TEXT, WISSEN, EffortLevel.EXPENSIVE)
    assert think == ["-"] and ende["status"] == "completed"


def test_chat_vorgabe_erreicht_kein_nicht_denkmodell():
    think, ende = _chatlauf(NORMAL, lambda n: TEXT, WISSEN, EffortLevel.NORMAL)
    assert think == ["-"] and ende["status"] == "completed" and "denkphase" not in ende


def test_chat_ohne_denkphase_am_limit_kein_zweiter_aufruf_ohne_denkphase():
    """Ist die Antwort trotz ``think=False`` leer, gibt es keinen „Rückfall“ mehr – nur die normale Korrekturrunde."""
    think, ende = _chatlauf(DENKER, lambda n: LEER_AM_LIMIT, WISSEN, EffortLevel.NORMAL)
    assert all(t is False for t in think) and ende["denkphase"]["rueckfall"] is False
    assert ende["status"] == "failed" and DENKHINWEIS not in ende.get("hinweise", [])


# ================================================================== P2.5: Coding-Orchestrator
def _orchestrator(modell, antworten):
    client = _Client(antworten)
    router = SimpleNamespace(
        registry=SimpleNamespace(get=lambda name: modell),
        route=lambda role, effort, **kw: SimpleNamespace(model=modell.name, role=role),
    )
    return CodingOrchestrator(client, router), client


def _direkt(modell, antworten, aufgabe, effort):
    orchestrator, client = _orchestrator(modell, antworten)
    ergebnis = orchestrator.run(aufgabe, SimpleNamespace(), effort=effort)
    return ergebnis, client.think, [e for e in ergebnis.events if e.status == "THINKING_FALLBACK"]


def test_orchestrator_rueckfall_einmal_danach_der_ganze_lauf_ohne_denkphase():
    folge = {1: LEER_AM_LIMIT, 2: {"message": {"content": "Teil 1 der Erklärung."}, "done_reason": "length"}}
    ergebnis, think, rueckfaelle = _direkt(
        DENKER, lambda n: folge.get(n, {"message": {"content": "Teil 2 der Erklärung."}, "done_reason": "stop"}),
        ERKLAEREN, EffortLevel.EXPENSIVE,
    )
    assert think[0] == "-" and len(think) >= 3 and all(t is False for t in think[1:])   # Rückfall + Fortsetzung
    assert len(rueckfaelle) == 1 and rueckfaelle[0].detail == DENKHINWEIS
    assert ergebnis.answer.count(f"Hinweis: {DENKHINWEIS}") == 1 and "Teil 1 der Erklärung." in ergebnis.answer


def test_orchestrator_direktantwort_folgt_der_vorgabe_je_aufgabentyp():
    ergebnis, think, rueckfaelle = _direkt(DENKER, lambda n: TEXT, WISSEN, EffortLevel.NORMAL)
    assert think and all(t is False for t in think) and not rueckfaelle
    assert ergebnis.status == "completed" and DENKHINWEIS not in ergebnis.answer


def test_orchestrator_sendet_think_nie_an_nicht_denkmodelle():
    _, think, rueckfaelle = _direkt(NORMAL, lambda n: TEXT, WISSEN, EffortLevel.NORMAL)
    assert think and all(t == "-" for t in think) and not rueckfaelle


def test_planer_bekommt_nach_dem_rueckfall_einen_echten_plan_statt_des_standardplans():
    plan = {"objective": "Ziel", "steps": ["a", "b"], "files_to_inspect": ["x.py"]}
    orchestrator, client = _orchestrator(
        DENKER, lambda n: LEER_AM_LIMIT if n == 1 else {"message": {"content": json.dumps(plan)}, "done_reason": "stop"})
    ergebnis = orchestrator._create_plan(DENKER.name, "Aufgabe", {}, "Analyse", threading.Event(), None)
    assert json.loads(ergebnis) == plan and client.think == ["-", False]


def test_alle_modellaufrufe_des_orchestrators_laufen_ueber_chat():
    quelle = inspect.getsource(coding_orchestrator)
    assert quelle.count("self.client.chat(") == inspect.getsource(CodingOrchestrator._chat).count("self.client.chat(") == 2


# ================================================================== P2.5: Benchmark
@pytest.mark.parametrize("modell, erste, think_erwartet, punkte", [
    (DENKER, LEER_AM_LIMIT, ["-", False], 1.0),            # ohne Regel bekäme das Denk-Modell 0 Punkte
    (NORMAL, LEER_AM_LIMIT, ["-"], 0.0),                    # kein Denk-Modell: unverändert, kein think
])
def test_benchmark_nutzt_dieselbe_regel(tmp_path, modell, erste, think_erwartet, punkte):
    client = _Client(lambda n: erste if n == 1 else {"message": {"content": "ok"}, "done_reason": "stop"})
    registry = SimpleNamespace(models=(modell,), refresh=lambda: ())
    runner = ModelBenchmarkRunner(client, registry, ModelProfileStore(tmp_path / "profile.json"))

    def fall():
        return [{"role": "user", "content": "Sag ok."}], None, None, lambda nachricht: nachricht.get("content") == "ok", "ok"
    ergebnis = runner._run_case(modell.name, AgentRole.GENERAL, fall, threading.Event())
    assert client.think == think_erwartet and ergebnis.score == punkte
