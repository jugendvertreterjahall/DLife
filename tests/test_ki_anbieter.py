"""KI-Schicht: Anbieter (mit nachgestellter HTTP-/SDK-Schicht), Routing, Modellverwaltung.

Kein Test spricht mit einem echten Dienst. Geprüft wird die Übersetzung der
Formate, die Fehlerbehandlung und die Entscheidungslogik – nicht, ob ein
bestimmter Anbieter erreichbar ist.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from src.infrastructure.ai import routing
from src.infrastructure.ai.model_manager import EigenerEndpunkt, ModelManager
from src.infrastructure.ai.providers.anthropic_provider import AnthropicProvider
from src.infrastructure.ai.providers.base import (
    ChatErgebnis,
    ModellInfo,
    ProviderAbgebrochen,
    ProviderFehler,
    Verbrauch,
    verbindung_pruefen,
    werkzeug_paare_bereinigen,
)
from src.infrastructure.ai.providers.openai_compat import OpenAIKompatiblerProvider
from src.infrastructure.ai.usage_store import Preis, UsageStore

WERKZEUG = {"type": "function", "function": {
    "name": "create_todo", "description": "ToDo anlegen",
    "parameters": {"type": "object", "properties": {"titel": {"type": "string"}}, "required": ["titel"]},
}}


# =========================================================================== HTTP-Attrappe
class FakeAntwort:
    def __init__(self, status=200, daten=None, zeilen=None, kopf=None):
        self.status_code = status
        self._daten = daten
        self._zeilen = zeilen or []
        self.headers = kopf or {}
        self.geschlossen = False

    def json(self):
        if self._daten is None:
            raise ValueError("kein JSON")
        return self._daten

    def iter_lines(self, decode_unicode=False):
        yield from self._zeilen

    def close(self):
        self.geschlossen = True


class FakeSession:
    def __init__(self, *antworten):
        self.antworten = list(antworten)
        self.anfragen = []

    def request(self, methode, url, **kwargs):
        self.anfragen.append((methode, url, kwargs))
        return self.antworten.pop(0)


def _openai(session, schluessel="sk-test-nicht-echt", **kwargs):
    return OpenAIKompatiblerProvider(lambda: schluessel, session=session, schlafen=lambda s: None, **kwargs)


# =========================================================================== OpenAI-kompatibel
def test_openai_modell_liste_und_authentifizierung():
    session = FakeSession(FakeAntwort(daten={"data": [{"id": "b-modell"}, {"id": "a-modell"}, {"id": "a-modell"}]}))
    provider = _openai(session)
    modelle = provider.modelle()
    assert [m.name for m in modelle] == ["a-modell", "b-modell"]
    assert modelle[0].referenz == "openai:a-modell" and modelle[0].lokal is False
    methode, url, kwargs = session.anfragen[0]
    assert (methode, url) == ("GET", "https://api.openai.com/v1/models")
    assert kwargs["headers"]["Authorization"] == "Bearer sk-test-nicht-echt"


def test_openai_chat_uebersetzt_werkzeugaufrufe_in_beide_richtungen():
    session = FakeSession(FakeAntwort(daten={
        "choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
            {"id": "call_9", "type": "function", "function": {"name": "create_todo", "arguments": '{"titel": "Milch"}'}},
        ]}}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 15},
    }))
    provider = _openai(session)
    verlauf = [
        {"role": "system", "content": "Du bist Jarvis."},
        {"role": "user", "content": "alt"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "search_todos", "arguments": {"query": "x"}}}]},
        {"role": "tool", "tool_call_id": "call_1", "tool_name": "search_todos", "content": '{"success": true}'},
        {"role": "user", "content": "Lege ein ToDo Milch an"},
    ]
    ergebnis = provider.chat("modell-x", verlauf, werkzeuge=[WERKZEUG])

    assert ergebnis.tool_calls == [
        {"id": "call_9", "type": "function", "function": {"name": "create_todo", "arguments": {"titel": "Milch"}}}
    ]
    assert ergebnis.verbrauch == Verbrauch(120, 15)
    gesendet = session.anfragen[0][2]["json"]
    assert gesendet["tools"] == [WERKZEUG] and "stream" not in gesendet
    assistent = gesendet["messages"][2]
    assert assistent["tool_calls"][0]["function"]["arguments"] == '{"query": "x"}'  # API will JSON-Text
    assert gesendet["messages"][3] == {"role": "tool", "tool_call_id": "call_1", "content": '{"success": true}'}


def test_openai_streaming_setzt_text_und_werkzeugfragmente_zusammen():
    zeilen = [
        'data: {"choices":[{"delta":{"content":"Hal"}}]}',
        "",
        'data: {"choices":[{"delta":{"content":"lo"}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"create_todo","arguments":"{\\"tit"}}]}}]}',
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"el\\": \\"A\\"}"}}]},"finish_reason":"tool_calls"}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":3}}',
        "data: [DONE]",
    ]
    session = FakeSession(FakeAntwort(zeilen=zeilen))
    tokens = []
    ergebnis = _openai(session).chat("m", [{"role": "user", "content": "hi"}], on_token=tokens.append)
    assert tokens == ["Hal", "lo"] and ergebnis.text == "Hallo"
    assert ergebnis.tool_calls[0]["function"] == {"name": "create_todo", "arguments": {"titel": "A"}}
    assert ergebnis.verbrauch == Verbrauch(7, 3) and ergebnis.stop_grund == "tool_calls"
    assert session.anfragen[0][2]["json"]["stream"] is True


def test_openai_abbruch_waehrend_des_streams():
    abbruch = threading.Event()

    def zeilen():
        yield 'data: {"choices":[{"delta":{"content":"a"}}]}'
        abbruch.set()
        yield 'data: {"choices":[{"delta":{"content":"b"}}]}'

    antwort = FakeAntwort(zeilen=zeilen())
    with pytest.raises(ProviderAbgebrochen):
        _openai(FakeSession(antwort)).chat("m", [{"role": "user", "content": "hi"}], cancel_event=abbruch)
    assert antwort.geschlossen


@pytest.mark.parametrize("status, art", [(401, "anmeldung"), (403, "anmeldung"), (404, "modell_unbekannt"), (400, "ungueltige_anfrage")])
def test_openai_fehler_ohne_wiederholung(status, art):
    session = FakeSession(FakeAntwort(status=status, daten={"error": {"message": "nein"}}))
    with pytest.raises(ProviderFehler) as fehler:
        _openai(session).modelle()
    assert fehler.value.art == art
    assert len(session.anfragen) == 1
    assert "sk-test-nicht-echt" not in str(fehler.value)


def test_openai_wiederholt_bei_limit_und_serverfehler_und_gibt_dann_auf():
    wartezeiten = []
    session = FakeSession(
        FakeAntwort(status=429, daten={"error": {"message": "langsam"}}, kopf={"Retry-After": "2"}),
        FakeAntwort(status=503, daten={"error": {"message": "weg"}}),
        FakeAntwort(daten={"data": [{"id": "m"}]}),
    )
    provider = OpenAIKompatiblerProvider(lambda: "k", session=session, schlafen=wartezeiten.append)
    assert [m.name for m in provider.modelle()] == ["m"]
    assert wartezeiten == [2.0, 3.0]

    dauerhaft = FakeSession(*[FakeAntwort(status=429, daten={"error": {"message": "x"}}) for _ in range(3)])
    with pytest.raises(ProviderFehler) as fehler:
        _openai(dauerhaft).modelle()
    assert fehler.value.art == "limit" and len(dauerhaft.anfragen) == 3


def test_openai_wartet_nicht_minutenlang_auf_ein_limit():
    session = FakeSession(FakeAntwort(status=429, daten={"error": {"message": "x"}}, kopf={"Retry-After": "600"}))
    with pytest.raises(ProviderFehler) as fehler:
        _openai(session).modelle()
    assert fehler.value.warten_sekunden == 600 and len(session.anfragen) == 1


def test_ohne_schluessel_kein_netzwerkzugriff():
    session = FakeSession()
    provider = _openai(session, schluessel="")
    assert provider.konfiguriert() is False
    assert verbindung_pruefen(provider).ok is False
    with pytest.raises(ProviderFehler) as fehler:
        provider.chat("m", [{"role": "user", "content": "x"}])
    assert fehler.value.art == "nicht_konfiguriert" and session.anfragen == []


def test_eigener_endpunkt_ohne_schluessel_sendet_keinen_auth_header():
    session = FakeSession(FakeAntwort(daten={"data": []}))
    provider = _openai(session, schluessel="", anbieter_id="lokal", bezeichnung="Lokal",
                       basis_url="http://localhost:1234/v1/", schluessel_noetig=False)
    provider.modelle()
    assert session.anfragen[0][1] == "http://localhost:1234/v1/models"
    assert "Authorization" not in session.anfragen[0][2]["headers"]


# =========================================================================== Verlauf bereinigen
def test_verwaiste_werkzeugnachrichten_werden_entfernt():
    verlauf = [
        {"role": "tool", "tool_call_id": "weg", "content": "ergebnis ohne aufruf"},
        {"role": "user", "content": "frage"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "a", "arguments": {}}}]},
        {"role": "tool", "content": "ok"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "x", "function": {"name": "b", "arguments": {}}}]},
        {"role": "user", "content": "neue frage"},
    ]
    sauber = werkzeug_paare_bereinigen(verlauf)
    assert [n["role"] for n in sauber] == ["user", "assistant", "tool", "user"]
    assert sauber[1]["tool_calls"][0]["id"] == sauber[2]["tool_call_id"] == "call_1"
    assert verlauf[2]["tool_calls"][0].get("id") is None  # Eingabe bleibt unverändert


def test_assistent_mit_text_behaelt_text_wenn_aufruf_unbeantwortet_bleibt():
    sauber = werkzeug_paare_bereinigen([
        {"role": "user", "content": "f"},
        {"role": "assistant", "content": "Ich schaue nach.", "_native": ["roh"],
         "tool_calls": [{"id": "x", "function": {"name": "b", "arguments": {}}}]},
    ])
    assert sauber[1] == {"role": "assistant", "content": "Ich schaue nach."}


# =========================================================================== Anthropic (SDK-Attrappe)
class FakeStream:
    def __init__(self, ereignisse, final):
        self._ereignisse, self._final = ereignisse, final
        self.geschlossen = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.geschlossen = True
        return False

    def __iter__(self):
        return iter(self._ereignisse)

    def get_final_message(self):
        return self._final


class FakeMessages:
    def __init__(self, final=None, ereignisse=(), fehler=None):
        self.final, self.ereignisse, self.fehler = final, list(ereignisse), fehler
        self.aufrufe = []
        self.letzter_stream = None

    def stream(self, **parameter):
        self.aufrufe.append(parameter)
        if self.fehler is not None:
            raise self.fehler
        self.letzter_stream = FakeStream(self.ereignisse, self.final)
        return self.letzter_stream


def _nachricht(bloecke, stop="end_turn", modell="claude-opus-5-5", **extra):
    return SimpleNamespace(content=bloecke, stop_reason=stop, model=modell,
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20,
                                                 cache_read_input_tokens=30, cache_creation_input_tokens=0), **extra)


def _text(text):
    return SimpleNamespace(type="text", text=text)


def _tool_use(call_id, name, eingabe):
    return SimpleNamespace(type="tool_use", id=call_id, name=name, input=eingabe)


def _anthropic(messages, beta_messages=None, modelle=(), **kwargs):
    client = SimpleNamespace(
        messages=messages,
        beta=SimpleNamespace(messages=beta_messages or messages),
        models=SimpleNamespace(list=lambda: list(modelle)),
    )
    return AnthropicProvider(lambda: "sk-ant-test-nicht-echt", client_fabrik=lambda key: client, **kwargs), client


def test_anthropic_nachrichten_und_werkzeuge_werden_korrekt_umgewandelt():
    verlauf = [
        {"role": "system", "content": "Du bist Jarvis."},
        {"role": "assistant", "content": "verwaister Anfang"},
        {"role": "user", "content": "Lege zwei ToDos an"},
        {"role": "assistant", "content": "Mache ich.", "tool_calls": [
            {"id": "t1", "function": {"name": "create_todo", "arguments": {"titel": "A"}}},
            {"id": "t2", "function": {"name": "create_todo", "arguments": {"titel": "B"}}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "ok A"},
        {"role": "tool", "tool_call_id": "t2", "content": "ok B"},
        {"role": "user", "content": "Danke, weiter"},
    ]
    system, messages = AnthropicProvider.nachrichten_umwandeln(verlauf)
    assert system == "Du bist Jarvis."
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "user"]  # beginnt mit user
    assert messages[1]["content"][0] == {"type": "text", "text": "Mache ich."}
    assert messages[1]["content"][1] == {"type": "tool_use", "id": "t1", "name": "create_todo", "input": {"titel": "A"}}
    # beide Ergebnisse in EINER user-Nachricht
    assert messages[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "t1", "content": "ok A"},
        {"type": "tool_result", "tool_use_id": "t2", "content": "ok B"},
    ]
    assert AnthropicProvider.werkzeuge_umwandeln([WERKZEUG]) == [{
        "name": "create_todo", "description": "ToDo anlegen", "input_schema": WERKZEUG["function"]["parameters"],
    }]


def test_anthropic_chat_streamt_und_liefert_werkzeugaufruf_mit_rohbloecken():
    bloecke = [SimpleNamespace(type="thinking", thinking=""), _text("Ich lege es an."), _tool_use("tu_1", "create_todo", {"titel": "Milch"})]
    messages = FakeMessages(final=_nachricht(bloecke, stop="tool_use", modell="claude-haiku-4-5"),
                            ereignisse=[SimpleNamespace(type="text", text="Ich lege "), SimpleNamespace(type="input_json"),
                                        SimpleNamespace(type="text", text="es an.")])
    provider, _ = _anthropic(messages)
    tokens = []
    ergebnis = provider.chat("claude-haiku-4-5", [{"role": "system", "content": "S"}, {"role": "user", "content": "Milch"}],
                             werkzeuge=[WERKZEUG], on_token=tokens.append)

    assert tokens == ["Ich lege ", "es an."] and ergebnis.text == "Ich lege es an."
    assert ergebnis.tool_calls == [{"id": "tu_1", "type": "function",
                                    "function": {"name": "create_todo", "arguments": {"titel": "Milch"}}}]
    assert ergebnis.assistant_message["_native"] == bloecke          # inkl. Thinking-Block, unverändert
    assert ergebnis.verbrauch == Verbrauch(130, 20)                  # Cache-Tokens zählen zur Eingabe
    gesendet = messages.aufrufe[0]
    assert gesendet["system"] == "S" and gesendet["tools"][0]["name"] == "create_todo"
    assert gesendet["max_tokens"] == 64000
    assert not {"thinking", "temperature", "top_p", "tool_choice", "betas", "fallbacks"} & set(gesendet)

    # zweiter Zug: Rohblöcke gehen unverändert zurück
    _, folge = AnthropicProvider.nachrichten_umwandeln([
        {"role": "user", "content": "Milch"}, ergebnis.assistant_message,
        {"role": "tool", "tool_call_id": "tu_1", "content": "ok"},
    ])
    assert folge[1] == {"role": "assistant", "content": bloecke}


def test_anthropic_aktiviert_ablehnungs_fallback_nur_fuer_vorgesehene_modelle():
    normal, beta = FakeMessages(final=_nachricht([_text("ok")])), FakeMessages(final=_nachricht([_text("ok")], modell="claude-opus-4-8"))
    provider, _ = _anthropic(normal, beta)
    ergebnis = provider.chat("claude-opus-5-5", [{"role": "user", "content": "x"}])
    assert normal.aufrufe == [] and beta.aufrufe[0]["fallbacks"] == "default"
    assert beta.aufrufe[0]["betas"] == ["server-side-fallback-2026-07-01"]
    assert ergebnis.modell == "claude-opus-4-8"       # das Modell, das tatsächlich geantwortet hat

    aus, beta2 = FakeMessages(final=_nachricht([_text("ok")])), FakeMessages()
    provider, _ = _anthropic(aus, beta2, ablehnungs_fallback=False)
    provider.chat("claude-opus-5-5", [{"role": "user", "content": "x"}])
    assert beta2.aufrufe == [] and "fallbacks" not in aus.aufrufe[0]


def test_anthropic_wiederholt_ohne_fallback_wenn_die_api_ihn_nicht_kennt():
    class BadRequestError(Exception):
        message = "fallbacks: unknown parameter"

    normal = FakeMessages(final=_nachricht([_text("ok")]))
    provider, _ = _anthropic(normal, FakeMessages(fehler=BadRequestError()))
    assert provider.chat("claude-opus-5-5", [{"role": "user", "content": "x"}]).text == "ok"
    assert len(normal.aufrufe) == 1


def test_anthropic_ablehnung_und_abgeschnittener_aufruf_werden_nicht_ausgefuehrt():
    ablehnung = _nachricht([], stop="refusal", stop_details=SimpleNamespace(category="cyber", explanation=""))
    provider, _ = _anthropic(FakeMessages(final=ablehnung))
    with pytest.raises(ProviderFehler) as fehler:
        provider.chat("claude-haiku-4-5", [{"role": "user", "content": "x"}])
    assert fehler.value.art == "abgelehnt" and "cyber" in str(fehler.value)

    abgeschnitten = _nachricht([_tool_use("t", "create_todo", {"tit": 1})], stop="max_tokens")
    provider, _ = _anthropic(FakeMessages(final=abgeschnitten))
    with pytest.raises(ProviderFehler) as fehler:
        provider.chat("claude-haiku-4-5", [{"role": "user", "content": "x"}])
    assert fehler.value.art == "antwort"


def test_anthropic_abbruch_schliesst_den_stream():
    abbruch = threading.Event()
    abbruch.set()
    messages = FakeMessages(final=_nachricht([_text("x")]), ereignisse=[SimpleNamespace(type="text", text="a")])
    provider, _ = _anthropic(messages)
    with pytest.raises(ProviderAbgebrochen):
        provider.chat("claude-haiku-4-5", [{"role": "user", "content": "x"}], cancel_event=abbruch)
    assert messages.letzter_stream.geschlossen


@pytest.mark.parametrize("name, status, art", [
    ("AuthenticationError", 401, "anmeldung"), ("PermissionDeniedError", 403, "anmeldung"),
    ("NotFoundError", 404, "modell_unbekannt"), ("RateLimitError", 429, "limit"),
    ("BadRequestError", 400, "ungueltige_anfrage"), ("APIConnectionError", None, "nicht_erreichbar"),
    ("InternalServerError", 500, "nicht_erreichbar"), ("OverloadedError", 529, "nicht_erreichbar"),
])
def test_anthropic_sdk_fehler_werden_uebersetzt(name, status, art):
    fehlerklasse = type(name, (Exception,), {"status_code": status, "message": "detail"})
    provider, _ = _anthropic(FakeMessages(fehler=fehlerklasse()))
    with pytest.raises(ProviderFehler) as fehler:
        provider.chat("claude-haiku-4-5", [{"role": "user", "content": "x"}])
    assert fehler.value.art == art
    assert "sk-ant-test" not in str(fehler.value)


def test_anthropic_modell_liste_kommt_von_der_api_und_begrenzt_max_tokens():
    eintraege = [SimpleNamespace(id="claude-klein", display_name="Claude Klein", max_input_tokens=200000, max_tokens=8000)]
    messages = FakeMessages(final=_nachricht([_text("ok")]))
    provider, _ = _anthropic(messages, modelle=eintraege)
    modelle = provider.modelle()
    assert modelle == [ModellInfo("anthropic", "claude-klein", "Claude Klein", False, 200000, 8000, True)]
    provider.chat("claude-klein", [{"role": "user", "content": "x"}])
    assert messages.aufrufe[0]["max_tokens"] == 8000


def test_anthropic_sdk_ist_installiert_und_bietet_die_genutzte_schnittstelle():
    """Schützt vor API-Drift: die echten SDK-Methoden müssen die genutzten Parameter kennen."""
    anthropic = pytest.importorskip("anthropic")
    import inspect

    client = anthropic.Anthropic(api_key="sk-ant-test-nicht-echt")
    parameter = set(inspect.signature(client.messages.stream).parameters)
    assert {"model", "max_tokens", "messages", "system", "tools"} <= parameter
    beta = set(inspect.signature(client.beta.messages.stream).parameters)
    assert {"betas", "fallbacks"} <= beta
    assert callable(client.models.list)
    for name in ("AuthenticationError", "PermissionDeniedError", "NotFoundError", "RateLimitError",
                 "BadRequestError", "APIConnectionError", "APITimeoutError"):
        assert hasattr(anthropic, name)


# =========================================================================== Routing
def _entscheide(richtlinie, frage="Wie spät ist es?", **kwargs):
    kwargs.setdefault("cloud_modelle_verfuegbar", frozenset({"anthropic:schnell", "anthropic:stark"}))
    return routing.entscheide(richtlinie, frage=frage, **kwargs)


def test_standard_ist_nur_lokal():
    entscheidung = _entscheide(routing.RoutingRichtlinie())
    assert entscheidung.lokal and entscheidung.modell is None and "nur lokal" in entscheidung.begruendung


def test_lokal_bevorzugt_nutzt_cloud_nur_fuer_anspruchsvolles():
    richtlinie = routing.RoutingRichtlinie(modus=routing.MODUS_LOKAL_BEVORZUGT,
                                           schnell_modell="anthropic:schnell", stark_modell="anthropic:stark")
    assert _entscheide(richtlinie).lokal
    assert _entscheide(richtlinie, rolle="coding").modell == "anthropic:stark"
    assert _entscheide(richtlinie, aufwand="Maximal").modell == "anthropic:stark"
    assert _entscheide(richtlinie, frage="x" * 5000).modell == "anthropic:stark"
    assert _entscheide(richtlinie, lokal_verfuegbar=False).modell == "anthropic:schnell"


def test_cloud_bevorzugt_faellt_auf_lokal_zurueck_wenn_modell_fehlt():
    richtlinie = routing.RoutingRichtlinie(modus=routing.MODUS_CLOUD_BEVORZUGT, schnell_modell="anthropic:schnell")
    assert _entscheide(richtlinie).modell == "anthropic:schnell"
    assert _entscheide(richtlinie, rolle="coding").lokal                      # kein starkes Modell festgelegt
    assert _entscheide(richtlinie, cloud_modelle_verfuegbar=frozenset()).lokal  # nicht verfügbar


@pytest.mark.parametrize("frage", [
    "Mein Passwort ist hunter2, merk dir das", "Die IBAN lautet DE00 1234", "Was bedeutet meine Diagnose?",
    "Hier ist mein API-Key", "Das ist vertraulich",
])
def test_vertrauliches_bleibt_lokal_auch_bei_cloud_bevorzugt(frage):
    richtlinie = routing.RoutingRichtlinie(modus=routing.MODUS_CLOUD_BEVORZUGT, schnell_modell="anthropic:schnell",
                                           stark_modell="anthropic:stark")
    entscheidung = _entscheide(richtlinie, frage=frage, lokal_verfuegbar=False)
    assert entscheidung.lokal and "Vertraulich" in entscheidung.begruendung


def test_ausdruecklich_gewaehltes_cloud_modell_wird_bei_vertraulichem_verweigert():
    richtlinie = routing.RoutingRichtlinie()
    with pytest.raises(routing.RoutingAbgelehnt):
        _entscheide(richtlinie, frage="mein Kennwort lautet x", gewuenschtes_modell="openai:m", gewuenschtes_ist_cloud=True)
    with pytest.raises(routing.RoutingAbgelehnt):
        _entscheide(richtlinie, vertraulich=True, gewuenschtes_modell="openai:m", gewuenschtes_ist_cloud=True)
    # lokal gewählt ist immer in Ordnung, und ohne Sperre gilt die ausdrückliche Wahl
    assert _entscheide(richtlinie, frage="mein Kennwort", gewuenschtes_modell="llama3").lokal
    offen = routing.RoutingRichtlinie(vertrauliches_nur_lokal=False)
    assert _entscheide(offen, frage="mein Kennwort", gewuenschtes_modell="openai:m", gewuenschtes_ist_cloud=True).modell == "openai:m"


def test_richtlinie_uebersteht_kaputte_konfiguration():
    assert routing.RoutingRichtlinie.aus_dict(None) == routing.RoutingRichtlinie()
    assert routing.RoutingRichtlinie.aus_dict({"modus": "quatsch", "stark_modell": 5}).modus == routing.MODUS_NUR_LOKAL
    richtlinie = routing.RoutingRichtlinie(modus=routing.MODUS_CLOUD_BEVORZUGT, stark_modell="a:b")
    assert routing.RoutingRichtlinie.aus_dict(richtlinie.als_dict()) == richtlinie


# =========================================================================== Verbrauch
def test_verbrauch_kosten_nur_mit_bekanntem_preis(tmp_path):
    store = UsageStore(tmp_path / "v.db")
    preis = Preis(eingabe=4.0, ausgabe=20.0)
    store.erfassen(anbieter="anthropic", modell="m", eingabe_tokens=1_000_000, ausgabe_tokens=500_000, preis=preis, dauer_ms=100)
    store.erfassen(anbieter="anthropic", modell="m", eingabe_tokens=10, ausgabe_tokens=5, erfolg=False, fehlerart="limit", preis=preis)
    store.erfassen(anbieter="openai", modell="x", eingabe_tokens=10, ausgabe_tokens=5)
    store.erfassen(anbieter="ollama", modell="llama", eingabe_tokens=1, ausgabe_tokens=1, preis=Preis(0, 0))

    zeilen = {(z.anbieter, z.modell): z for z in store.zusammenfassung()}
    assert zeilen[("anthropic", "m")].kosten_usd == pytest.approx(14.0)
    assert zeilen[("anthropic", "m")].aufrufe == 2 and zeilen[("anthropic", "m")].fehler == 1
    assert zeilen[("openai", "x")].kosten_usd is None            # unbekannt, nicht 0
    assert zeilen[("ollama", "llama")].kosten_usd == 0.0
    assert store.gesamt() == {"aufrufe": 4, "fehler": 1, "eingabe_tokens": 1_000_021, "ausgabe_tokens": 500_011}
    with store._verbindung() as conn:                              # kurze Verbindung je Vorgang (E39)
        spalten = [z[1] for z in conn.execute("PRAGMA table_info(ki_aufrufe)")]
    assert not {"prompt", "inhalt", "antwort", "text"} & set(spalten)   # keine Inhalte in der Statistik
    store.close()


# =========================================================================== Modellverwaltung
class FakeKeys:
    def __init__(self, **werte):
        self.werte = dict(werte)

    def get_key(self, name):
        return self.werte.get(name, "")

    def set_key(self, name, wert):
        self.werte[name] = wert


class FakeProvider:
    lokal = False

    def __init__(self, schluessel_quelle, *, anbieter_id="anthropic", bezeichnung="Fake", **kwargs):
        self.id, self.bezeichnung, self.kwargs = anbieter_id, bezeichnung, kwargs
        self._schluessel = schluessel_quelle
        self.aufrufe = []
        self.fehler = None

    def konfiguriert(self):
        return bool(self._schluessel())

    def modelle(self):
        if self.fehler:
            raise self.fehler
        return [ModellInfo(self.id, "gross"), ModellInfo(self.id, "klein")]

    def chat(self, modell, nachrichten, **kwargs):
        self.aufrufe.append((modell, nachrichten, kwargs))
        if self.fehler:
            raise self.fehler
        return ChatErgebnis(text="antwort", modell=modell, verbrauch=Verbrauch(1000, 500),
                            assistant_message={"role": "assistant", "content": "antwort"})


def _manager(tmp_path, **schluessel):
    return ModelManager(tmp_path, FakeKeys(**schluessel), None,
                        provider_fabriken={"openai": FakeProvider, "anthropic": FakeProvider})


def test_referenzen_unterscheiden_cloud_und_ollama(tmp_path):
    manager = _manager(tmp_path)
    assert manager.zerlegen("anthropic:claude-x") == ("anthropic", "claude-x")
    assert manager.zerlegen("qwen2.5-coder:latest") == ("ollama", "qwen2.5-coder:latest")   # Ollama-Tag, kein Anbieter
    assert manager.zerlegen("llama3") == ("ollama", "llama3")
    assert manager.ist_cloud("openai:m") and not manager.ist_cloud("gemma:latest") and not manager.ist_cloud(None)


def test_katalog_enthaelt_nur_eingerichtete_anbieter_und_meldet_fehler(tmp_path):
    manager = _manager(tmp_path, Anthropic="k")
    manager.katalog_aktualisieren()
    assert {m.referenz for m in manager.katalog()} == {"anthropic:gross", "anthropic:klein"}
    manager.anbieter_fuer("anthropic").fehler = ProviderFehler("anmeldung", "Schlüssel abgelehnt")
    manager.katalog_aktualisieren()
    assert manager.katalog() == [] and manager.katalog_fehler() == {"anthropic": "Schlüssel abgelehnt"}
    assert manager.verbindung_pruefen("openai").ok is False        # kein Schlüssel → kein Netzwerk
    assert manager.verbindung_pruefen("anthropic").meldung == "Schlüssel abgelehnt"


def test_chat_protokolliert_verbrauch_kosten_und_fehler_ohne_inhalte(tmp_path):
    manager = _manager(tmp_path, Anthropic="k")
    manager.preis_setzen("anthropic:gross", 4.0, 20.0)
    ergebnis = manager.chat("anthropic:gross", [{"role": "user", "content": "streng geheimer prompt"}], aufgabe="general")
    assert ergebnis.text == "antwort"
    provider = manager.anbieter_fuer("anthropic")
    assert provider.aufrufe[0][0] == "gross"
    provider.fehler = ProviderFehler("limit", "zu viel")
    with pytest.raises(ProviderFehler):
        manager.chat("anthropic:gross", [{"role": "user", "content": "x"}])

    zeile = manager.verbrauch.zusammenfassung()[0]
    assert (zeile.aufrufe, zeile.fehler, zeile.eingabe_tokens, zeile.ausgabe_tokens) == (2, 1, 1000, 500)
    assert zeile.kosten_usd == pytest.approx(0.014)
    assert b"streng geheimer prompt" not in (tmp_path / "Jarvis_Ordner" / "ki_nutzung.db").read_bytes()
    with pytest.raises(ProviderFehler):
        manager.chat("unbekannt-anbieter:m", [{"role": "user", "content": "x"}])  # → Ollama, nicht vorhanden


def test_konfiguration_wird_gespeichert_und_enthaelt_keine_schluessel(tmp_path):
    manager = _manager(tmp_path, Anthropic="sk-ant-geheim")
    manager.richtlinie_setzen(routing.RoutingRichtlinie(modus=routing.MODUS_LOKAL_BEVORZUGT, stark_modell="anthropic:gross"))
    manager.eigenen_endpunkt_speichern(EigenerEndpunkt("mein-server", "Mein Server", "https://ki.example.org/v1"))
    manager.schluessel_setzen("mein-server", "eigener-geheimer-key")

    datei = (tmp_path / "Jarvis_Ordner" / "ki_konfiguration.json").read_text(encoding="utf-8")
    assert "sk-ant-geheim" not in datei and "eigener-geheimer-key" not in datei
    neu = _manager(tmp_path, Anthropic="sk-ant-geheim")
    assert neu.richtlinie.stark_modell == "anthropic:gross"
    assert [e.id for e in neu.eigene_endpunkte()] == ["mein-server"]
    assert neu.zerlegen("mein-server:modell") == ("mein-server", "modell")
    # Richtlinienmodell eines eingerichteten Anbieters gilt als wählbar, auch bevor der Katalog geladen ist
    assert "anthropic:gross" in neu.cloud_referenzen()

    neu.eigenen_endpunkt_entfernen("mein-server")
    assert neu.eigene_endpunkte() == [] and neu.zerlegen("mein-server:modell")[0] == "ollama"


@pytest.mark.parametrize("endpunkt", [
    EigenerEndpunkt("openai", "x", "https://a.example/v1"),          # reservierte Kennung
    EigenerEndpunkt("Gross Schrift", "x", "https://a.example/v1"),   # ungültige Kennung
    EigenerEndpunkt("unsicher", "x", "http://a.example/v1"),         # Klartext-HTTP ins Netz
])
def test_unsichere_oder_ungueltige_endpunkte_werden_abgelehnt(tmp_path, endpunkt):
    with pytest.raises(ValueError):
        _manager(tmp_path).eigenen_endpunkt_speichern(endpunkt)


def test_nutzungsdatenbank_bleibt_nie_gesperrt(tmp_path):
    """E39 (12.12.2026, Offline-Prüfung): Die Verbindung blieb dauerhaft offen – unter Windows war ki_nutzung.db gesperrt,
    und „Backup wiederherstellen“ rollte im laufenden DLive jedes Mal zurück. Jetzt: kurze Verbindung je Vorgang."""
    datei = tmp_path / "Jarvis_Ordner" / "ki_nutzung.db"
    store = UsageStore(datei)
    store.erfassen(anbieter="ollama", modell="test-1")
    datei.unlink()                                       # vorher: PermissionError (WinError 32) unter Windows
    store.erfassen(anbieter="ollama", modell="test-2")   # legt Datei und Tabelle neu an
    assert store.gesamt()["aufrufe"] == 1 and [z.modell for z in store.zusammenfassung()] == ["test-2"]
    store.close()
