"""Werkzeug-Register (Berechtigung, Bestätigung, Protokoll) und Anbindung an Jarvis."""
from __future__ import annotations

import json
import threading

import pytest

from KI_Module.ki_manager import LocalAIManager
from src.infrastructure.ai import routing
from src.infrastructure.ai.model_manager import ModelManager
from src.infrastructure.ai.model_router import EffortLevel
from src.infrastructure.ai.ollama_client import OllamaCancelled, OllamaError
from src.infrastructure.ai.providers.base import ChatErgebnis, ModellInfo, ProviderAbgebrochen, Verbrauch
from src.infrastructure.ai.tool_registry import (
    ERLAUBT,
    FRAGEN,
    GESPERRT,
    AktionsProtokoll,
    Risiko,
    ToolBerechtigungen,
    ToolRegistry,
    ToolSpec,
    dlive_werkzeuge_registrieren,
)


def _registry(tmp_path):
    return ToolRegistry(ToolBerechtigungen(tmp_path / "rechte.json"), AktionsProtokoll(tmp_path / "protokoll.jsonl"))


def _spec(name, risiko, handler=None, **kwargs):
    return ToolSpec(name=name, beschreibung=f"Werkzeug {name}", parameter={"text": {"type": "string"}},
                    handler=handler or (lambda **a: f"ok {a}"), risiko=risiko, **kwargs)


# --------------------------------------------------------------------------- Berechtigungen
def test_lesen_und_schreiben_laufen_kritisch_fragt(tmp_path):
    registry = _registry(tmp_path)
    for name, risiko in (("lesen", Risiko.LESEN), ("schreiben", Risiko.SCHREIBEN), ("senden", Risiko.KRITISCH)):
        registry.registrieren(_spec(name, risiko))

    assert registry.ausfuehren("lesen", {"text": "a"})["success"] is True
    assert registry.ausfuehren("tool_schreiben", {"text": "a"})["success"] is True      # Präfix der Modelle

    ohne = registry.ausfuehren("senden", {"text": "a"})                                 # niemand kann bestätigen
    assert ohne["success"] is False and ohne["error"]["type"] == "NOT_CONFIRMED"

    gefragt = []
    def ja(spec, argumente, beschreibung):
        gefragt.append((spec.name, argumente, beschreibung))
        return True
    assert registry.ausfuehren("senden", {"text": "a"}, bestaetiger=ja)["success"] is True
    assert gefragt == [("senden", {"text": "a"}, "Werkzeug senden")]
    assert registry.ausfuehren("senden", {"text": "a"}, bestaetiger=lambda *a: False)["error"]["type"] == "NOT_CONFIRMED"


def test_nutzer_kann_sperren_und_einstellungen_ueberleben_neustart(tmp_path):
    registry = _registry(tmp_path)
    aufrufe = []
    registry.registrieren(_spec("schreiben", Risiko.SCHREIBEN, handler=lambda **a: aufrufe.append(a)))
    registry.berechtigungen.setzen("schreiben", GESPERRT)

    ergebnis = registry.ausfuehren("schreiben", {"text": "a"}, bestaetiger=lambda *a: True)
    assert ergebnis["error"]["type"] == "NOT_PERMITTED" and aufrufe == []
    assert registry.schemas() == []                      # gesperrte Werkzeuge werden dem Modell nicht angeboten

    neu = ToolBerechtigungen(tmp_path / "rechte.json")
    assert neu.stufe(_spec("schreiben", Risiko.SCHREIBEN)) == GESPERRT
    neu.setzen("schreiben", FRAGEN)
    assert ToolBerechtigungen(tmp_path / "rechte.json").stufe(_spec("schreiben", Risiko.SCHREIBEN)) == FRAGEN
    neu.zuruecksetzen("schreiben")
    assert ToolBerechtigungen(tmp_path / "rechte.json").stufe(_spec("schreiben", Risiko.SCHREIBEN)) == ERLAUBT
    with pytest.raises(ValueError):
        neu.setzen("schreiben", "immer")


def test_fehler_im_bestaetigungsdialog_bedeutet_nicht_ausfuehren(tmp_path):
    registry = _registry(tmp_path)
    aufrufe = []
    registry.registrieren(_spec("senden", Risiko.KRITISCH, handler=lambda **a: aufrufe.append(a)))

    def kaputt(*args):
        raise RuntimeError("Dialog abgestürzt")

    assert registry.ausfuehren("senden", {"text": "a"}, bestaetiger=kaputt)["error"]["type"] == "NOT_CONFIRMED"
    assert aufrufe == []


def test_unbekanntes_werkzeug_fehlende_angaben_und_handlerfehler(tmp_path):
    registry = _registry(tmp_path)

    def handler(text):
        if text == "fehlt":
            raise FileNotFoundError("nicht da")
        if text == "kaputt":
            raise RuntimeError("intern")
        raise ValueError("falsch")

    registry.registrieren(_spec("pruefen", Risiko.LESEN, handler=handler, pflichtfelder=("text",)))
    assert registry.ausfuehren("gibt_es_nicht", {})["error"]["type"] == "TOOL_UNAVAILABLE"
    fehlend = registry.ausfuehren("pruefen", {})
    assert fehlend["error"]["type"] == "INVALID_ARGUMENT" and fehlend["error"]["recoverable"] is True
    assert registry.ausfuehren("pruefen", {"text": "x"})["error"]["type"] == "INVALID_ARGUMENT"
    assert registry.ausfuehren("pruefen", {"text": "fehlt"})["error"]["type"] == "NOT_FOUND"
    assert registry.ausfuehren("pruefen", {"text": "kaputt"})["error"]["type"] == "EXECUTION_ERROR"
    assert registry.ausfuehren("pruefen", "kein dict")["error"]["type"] == "INVALID_ARGUMENT"
    with pytest.raises(ValueError):
        registry.registrieren(_spec("pruefen", Risiko.LESEN))


# --------------------------------------------------------------------------- Protokoll
def test_protokoll_enthaelt_entscheidungen_aber_keine_inhalte(tmp_path):
    registry = _registry(tmp_path)
    registry.registrieren(_spec("notiz", Risiko.SCHREIBEN, modul="notizen"))
    registry.registrieren(_spec("senden", Risiko.KRITISCH, modul="mail"))
    registry.ausfuehren("notiz", {"text": "Tagebuch: sehr privater Inhalt"})
    registry.ausfuehren("senden", {"text": "An den Chef"}, bestaetiger=lambda *a: True)
    registry.ausfuehren("senden", {"text": "Noch eine"}, bestaetiger=lambda *a: False)

    roh = (tmp_path / "protokoll.jsonl").read_text(encoding="utf-8")
    assert "privater Inhalt" not in roh and "An den Chef" not in roh
    eintraege = registry.protokoll.lesen()
    assert [(e["werkzeug"], e["entscheidung"], e["erfolg"]) for e in eintraege] == [
        ("senden", "abgelehnt", False), ("senden", "bestaetigt", True), ("notiz", "erlaubt", True),
    ]
    assert eintraege[2]["argumente"] == {"text": len("Tagebuch: sehr privater Inhalt")}
    assert eintraege[2]["modul"] == "notizen" and eintraege[1]["risiko"] == "kritisch"


def test_protokoll_waechst_nicht_unbegrenzt(tmp_path):
    protokoll = AktionsProtokoll(tmp_path / "p.jsonl")
    protokoll.MAX_BYTES = 2000
    registry = ToolRegistry(ToolBerechtigungen(tmp_path / "r.json"), protokoll)
    registry.registrieren(_spec("lesen", Risiko.LESEN))
    for _ in range(200):
        registry.ausfuehren("lesen", {"text": "a"})
    assert (tmp_path / "p.jsonl").stat().st_size < 4000
    assert protokoll.lesen(5)[0]["werkzeug"] == "lesen"


# --------------------------------------------------------------------------- bestehende DLive-Werkzeuge
class FakeDLiveTools:
    def tool_schemas(self):
        namen = ("create_todo", "search_todos", "create_file", "click", "type", "screenshot", "neu_und_unbekannt")
        return [{"type": "function", "function": {
            "name": name, "description": name,
            "parameters": {"type": "object", "properties": {"titel": {"type": "string"}}, "required": []},
        }} for name in namen]

    def __getattr__(self, name):
        if name.startswith("tool_"):
            return lambda **kwargs: f"{name} ausgeführt"
        raise AttributeError(name)


def test_dlive_werkzeuge_bekommen_risikostufen(tmp_path):
    registry = _registry(tmp_path)
    dlive_werkzeuge_registrieren(registry, FakeDLiveTools())
    stufen = {spec.name: spec.risiko for spec in registry.alle()}
    assert stufen["search_todos"] is Risiko.LESEN and stufen["create_todo"] is Risiko.SCHREIBEN
    assert {stufen["click"], stufen["type"], stufen["screenshot"], stufen["create_file"]} == {Risiko.KRITISCH}
    assert stufen["neu_und_unbekannt"] is Risiko.KRITISCH            # nicht eingestuft → vorsichtig

    sperre, entscheidung = registry.freigabe("click", {"x": 1})
    assert sperre["error"]["type"] == "NOT_CONFIRMED" and entscheidung == "abgelehnt"
    sperre, entscheidung = registry.freigabe("create_todo", {"titel": "x"})
    assert sperre is None and entscheidung == "erlaubt"
    registry.protokolliere_extern("create_todo", {"titel": "x"}, {"success": True}, entscheidung)
    assert registry.protokoll.lesen(1)[0]["erfolg"] is True


def test_alle_echten_dlive_werkzeuge_sind_ausdruecklich_eingestuft():
    """Ein neues Werkzeug in dlive_tools ohne Risikostufe soll auffallen."""
    from src.infrastructure.ai.dlive_tools import DLiveInternalTools
    from src.infrastructure.ai.tool_registry import _DLIVE_RISIKEN

    namen = {schema["function"]["name"] for schema in DLiveInternalTools.tool_schemas(object.__new__(DLiveInternalTools))}
    assert namen == set(_DLIVE_RISIKEN)


# --------------------------------------------------------------------------- Jarvis ↔ Anbieter
class FakeRegistry:
    def __init__(self, modelle=(), fehler=None):
        self.models = tuple(modelle)
        self.fehler = fehler

    def refresh(self):
        if self.fehler:
            raise self.fehler
        return self.models

    def get(self, name):
        return None


class FakeOllamaClient:
    base_url = "http://test"

    def __init__(self):
        self.aufrufe = []

    def chat(self, modell, nachrichten, **kwargs):
        self.aufrufe.append((modell, nachrichten))
        return {"message": {"role": "assistant", "content": "lokal"}, "prompt_eval_count": 11, "eval_count": 4}


class FakeRouter:
    def route(self, role, effort, **kwargs):
        from types import SimpleNamespace
        return SimpleNamespace(model=kwargs.get("preferred_model") or "llama-lokal")


class CloudProvider:
    lokal = False
    id = "anthropic"
    bezeichnung = "Fake"

    def __init__(self, *args, **kwargs):
        self.aufrufe = []
        self.abbrechen = False

    def konfiguriert(self):
        return True

    def modelle(self):
        return [ModellInfo("anthropic", "stark")]

    def chat(self, modell, nachrichten, **kwargs):
        self.aufrufe.append((modell, nachrichten, kwargs))
        if self.abbrechen:
            raise ProviderAbgebrochen()
        return ChatErgebnis(
            text="aus der cloud", modell=modell, verbrauch=Verbrauch(50, 10),
            tool_calls=[{"id": "t1", "type": "function", "function": {"name": "create_todo", "arguments": {"titel": "A"}}}],
            assistant_message={"role": "assistant", "content": "aus der cloud", "_native": ["roh"]},
        )


def _jarvis(tmp_path, richtlinie=None, registry=None):
    manager = object.__new__(LocalAIManager)
    manager._lock = threading.RLock()
    manager.data_dir = tmp_path
    manager.client = FakeOllamaClient()
    manager.registry = registry or FakeRegistry()
    manager.router = FakeRouter()

    class Keys:
        def get_key(self, name):
            return "k"

        def set_key(self, name, wert):
            pass

    manager._model_manager = ModelManager(tmp_path, Keys(), None,
                                          provider_fabriken={"openai": CloudProvider, "anthropic": CloudProvider})
    if richtlinie is not None:
        manager._model_manager.richtlinie_setzen(richtlinie)
    return manager


def test_standard_bleibt_lokal_und_zaehlt_verbrauch(tmp_path):
    jarvis = _jarvis(tmp_path)
    antwort = jarvis.answer("Wie geht es dir?")
    assert antwort.text == "lokal" and antwort.provider == "ollama" and antwort.model == "llama-lokal"
    assert "nur lokal" in " ".join(antwort.routing)
    assert jarvis.model_manager.anbieter_fuer("anthropic").aufrufe == []
    zeile = jarvis.model_manager.verbrauch.zusammenfassung()[0]
    assert (zeile.anbieter, zeile.eingabe_tokens, zeile.ausgabe_tokens) == ("ollama", 11, 4)


def test_ausdruecklich_gewaehltes_cloud_modell_bekommt_verlauf_mit_ids_und_rohbloecken(tmp_path):
    jarvis = _jarvis(tmp_path)
    verlauf = [
        {"role": "user", "content": "vorher"},
        {"role": "assistant", "content": "ich rufe", "_native": ["block"],
         "tool_calls": [{"id": "t0", "function": {"name": "search_todos", "arguments": {}}}]},
        {"role": "tool", "tool_name": "search_todos", "tool_call_id": "t0", "content": "{}"},
    ]
    antwort = jarvis.answer("Plane meinen Tag", model="anthropic:stark", history=verlauf, tools=[{"type": "function", "function": {"name": "create_todo", "parameters": {}}}])

    assert antwort.provider == "anthropic" and antwort.model == "anthropic:stark" and antwort.text == "aus der cloud"
    assert antwort.tool_calls[0]["id"] == "t1" and antwort.assistant_message["_native"] == ["roh"]
    assert jarvis.client.aufrufe == []                                    # Ollama wurde nicht angefragt
    modell, nachrichten, kwargs = jarvis.model_manager.anbieter_fuer("anthropic").aufrufe[0]
    assert modell == "stark" and nachrichten[0]["role"] == "system" and nachrichten[-1]["content"] == "Plane meinen Tag"
    assert nachrichten[2]["_native"] == ["block"] and nachrichten[3]["tool_call_id"] == "t0"
    assert kwargs["werkzeuge"][0]["function"]["name"] == "create_todo"


def test_lokaler_aufruf_bekommt_keine_anbieterfremden_felder(tmp_path):
    jarvis = _jarvis(tmp_path)
    jarvis.answer("weiter", history=[
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b", "_native": ["block"], "tool_calls": [{"id": "t0", "function": {"name": "x", "arguments": {}}}]},
        {"role": "tool", "tool_name": "x", "tool_call_id": "t0", "content": "{}"},
    ])
    gesendet = jarvis.client.aufrufe[0][1]
    assert all("_native" not in n and "tool_call_id" not in n for n in gesendet)


def test_vertrauliches_geht_nie_in_die_cloud(tmp_path):
    richtlinie = routing.RoutingRichtlinie(modus=routing.MODUS_CLOUD_BEVORZUGT,
                                           schnell_modell="anthropic:stark", stark_modell="anthropic:stark")
    jarvis = _jarvis(tmp_path, richtlinie)
    assert jarvis.answer("Was ist die Hauptstadt von Peru?").provider == "anthropic"
    assert jarvis.answer("Mein Passwort lautet hunter2").provider == "ollama"
    assert jarvis.answer("Fasse zusammen", vertraulich=True).provider == "ollama"            # z. B. E-Mail-Inhalt
    assert jarvis.answer("Und jetzt?", history=[{"rolle": "user", "text": "meine IBAN ist DE00"}]).provider == "ollama"
    with pytest.raises(routing.RoutingAbgelehnt):
        jarvis.answer("Mein Passwort lautet hunter2", model="anthropic:stark")
    assert len(jarvis.model_manager.anbieter_fuer("anthropic").aufrufe) == 1


def test_vorschau_fuer_chat_schleife_fragt_ollama_nur_bei_lokaler_antwort(tmp_path):
    kaputt = FakeRegistry(fehler=OllamaError("Ollama läuft nicht"))
    jarvis = _jarvis(tmp_path, registry=kaputt)
    modell, gruende = jarvis.modell_vorschau("Hallo", "anthropic:stark", EffortLevel.NORMAL)
    assert modell == "anthropic:stark" and "ausdrücklich" in gruende[0]
    with pytest.raises(OllamaError):
        jarvis.modell_vorschau("Hallo", None, EffortLevel.NORMAL)      # lokal nötig, aber nicht erreichbar

    lokal = _jarvis(tmp_path / "b", registry=FakeRegistry(modelle=("m",)))
    assert lokal.modell_vorschau("Hallo", None, EffortLevel.NORMAL)[0] == "llama-lokal"


def test_abbruch_in_der_cloud_wird_wie_ein_ollama_abbruch_gemeldet(tmp_path):
    jarvis = _jarvis(tmp_path)
    jarvis.model_manager.anbieter_fuer("anthropic").abbrechen = True
    with pytest.raises(OllamaCancelled):
        jarvis.answer("x", model="anthropic:stark")


def test_chat_schleife_fuehrt_werkzeugaufruf_eines_cloud_modells_aus(tmp_path):
    """Ende-zu-Ende über die echte Chat-Schleife: Cloud-Modell → Werkzeug → Abschluss."""
    from src.application.services.coding_agent_session import CodingAgentSession

    jarvis = _jarvis(tmp_path)
    session = object.__new__(CodingAgentSession)
    session.runtime = jarvis
    session.registry, session.router = jarvis.registry, jarvis.router
    import queue
    session.messages = queue.Queue()
    session._pending_approvals, session._approval_lock = {}, threading.Lock()
    session.pending_direct_action = None
    session.cancel_event = None

    ausgefuehrt = []

    def executor(name, argumente):
        ausgefuehrt.append((name, argumente))
        return {"success": True, "status": "success", "tool": name, "arguments": argumente, "result": "A (ID: 1)", "error": None}

    executor.tool_schemas = [{"type": "function", "function": {"name": "create_todo", "parameters": {}}}]
    executor.direct_intent = None
    session._run_chat("Plane etwas", EffortLevel.NORMAL, "anthropic:stark", [], executor, threading.Event())

    nachrichten = []
    while not session.messages.empty():
        nachrichten.append(session.messages.get())
    arten = [n.kind for n in nachrichten]
    assert ausgefuehrt == [("create_todo", {"titel": "A"})]
    assert arten[0] == "chat_started" and nachrichten[0].payload["model"] == "anthropic:stark"
    assert nachrichten[0].payload["routing"] == ["Modell wurde von dir ausdrücklich gewählt."]
    abschluss = next(n.payload for n in nachrichten if n.kind == "chat_completed")
    assert abschluss["status"] == "completed" and "ToDo „A“ erstellt" in abschluss["answer"]
    json.dumps([n.payload for n in nachrichten if n.kind != "models"], default=str)  # GUI-Nachrichten bleiben serialisierbar
