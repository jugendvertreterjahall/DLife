"""Claude über das offizielle Anthropic-SDK.

Das Paket ``anthropic`` ist optional und wird erst beim ersten Zugriff geladen;
ohne es bleibt DLive voll lauffähig, nur dieser Anbieter meldet „nicht installiert“.

Umgesetzte API-Regeln:

* Immer Streaming (``messages.stream`` + ``get_final_message``), damit lange
  Antworten nicht in HTTP-Timeouts laufen und Abbrechen sofort greift.
* ``thinking`` und Sampling-Parameter werden nicht gesetzt – aktuelle Modelle
  denken adaptiv von sich aus, ältere akzeptieren andere Werte. So funktioniert
  dieselbe Anfrage mit jedem Modell aus der Modell-Liste.
* ``stop_reason`` wird vor dem Lesen des Inhalts geprüft (``refusal``, ``max_tokens``).
* Für Modelle mit Sicherheits-Klassifikatoren wird standardmäßig der serverseitige
  Fallback aktiviert (abschaltbar): Lehnt das Modell ab, beantwortet ein anderes
  Claude-Modell dieselbe Anfrage im selben Aufruf.
* Die Modell-Liste kommt live von der API – es sind keine Modellnamen fest verdrahtet,
  außer dem Standardmodell für die erste Auswahl.

Nicht live geprüft: Ohne API-Schlüssel wurde gegen die echte API nicht getestet.
Die Tests (tests/test_ki_anbieter.py) verwenden einen nachgestellten SDK-Client.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from src.infrastructure.ai.providers.base import (
    ChatErgebnis,
    ModellInfo,
    Nachricht,
    ProviderAbgebrochen,
    ProviderFehler,
    TokenCallback,
    Verbrauch,
    werkzeug_paare_bereinigen,
)

log = logging.getLogger(__name__)

STANDARD_MODELL = "claude-opus-5-5"
_STREAM_MAX_TOKENS = 64000
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Modelle, für die Anthropic den serverseitigen Fallback bei Ablehnungen vorsieht.
_FALLBACK_MODELLE = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")


class AnthropicProvider:
    id = "anthropic"
    bezeichnung = "Anthropic (Claude)"
    lokal = False

    def __init__(
        self,
        schluessel_quelle: Callable[[], str],
        *,
        client_fabrik: Callable[[str], Any] | None = None,
        ablehnungs_fallback: bool = True,
    ):
        self._schluessel = schluessel_quelle
        self._client_fabrik = client_fabrik
        self._ablehnungs_fallback = ablehnungs_fallback
        self._client: Any = None
        self._client_schluessel = ""
        self._max_ausgabe: dict[str, int] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ Verwaltung
    @staticmethod
    def sdk_installiert() -> bool:
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False
        return True

    def konfiguriert(self) -> bool:
        return bool(self._schluessel())

    def _hole_client(self) -> Any:
        schluessel = self._schluessel()
        if not schluessel:
            raise ProviderFehler("nicht_konfiguriert", "Für Anthropic ist kein API-Schlüssel hinterlegt.")
        with self._lock:
            if self._client is None or schluessel != self._client_schluessel:
                if self._client_fabrik is not None:
                    self._client = self._client_fabrik(schluessel)
                else:
                    try:
                        import anthropic
                    except ImportError as exc:
                        raise ProviderFehler(
                            "nicht_konfiguriert",
                            "Das Paket 'anthropic' ist nicht installiert. Installation: pip install anthropic",
                        ) from exc
                    self._client = anthropic.Anthropic(api_key=schluessel, max_retries=2)
                self._client_schluessel = schluessel
            return self._client

    def modelle(self) -> list[ModellInfo]:
        client = self._hole_client()
        try:
            eintraege = list(client.models.list())
        except Exception as exc:
            raise self._fehler_uebersetzen(exc) from exc
        ergebnis = []
        for eintrag in eintraege:
            name = getattr(eintrag, "id", None)
            if not name:
                continue
            max_ausgabe = getattr(eintrag, "max_tokens", None)
            if isinstance(max_ausgabe, int) and max_ausgabe > 0:
                self._max_ausgabe[name] = max_ausgabe
            ergebnis.append(ModellInfo(
                anbieter=self.id, name=name, anzeige=getattr(eintrag, "display_name", "") or name,
                kontext_tokens=getattr(eintrag, "max_input_tokens", None),
                max_ausgabe_tokens=max_ausgabe if isinstance(max_ausgabe, int) else None,
                werkzeuge=True,
            ))
        return ergebnis

    # ------------------------------------------------------------------ Übersetzung
    @staticmethod
    def werkzeuge_umwandeln(werkzeuge: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        """OpenAI-Funktionsschema (DLive-intern) → Anthropic-Tooldefinition."""
        ergebnis = []
        for werkzeug in werkzeuge or []:
            funktion = werkzeug.get("function", werkzeug)
            if not isinstance(funktion, dict) or not funktion.get("name"):
                continue
            ergebnis.append({
                "name": funktion["name"],
                "description": funktion.get("description", ""),
                "input_schema": funktion.get("parameters") or {"type": "object", "properties": {}},
            })
        return ergebnis

    @staticmethod
    def nachrichten_umwandeln(nachrichten: list[Nachricht]) -> tuple[str, list[dict[str, Any]]]:
        """Gibt (System-Prompt, messages) im Anthropic-Format zurück."""
        system_teile: list[str] = []
        ergebnis: list[dict[str, Any]] = []
        for nachricht in werkzeug_paare_bereinigen(nachrichten):
            rolle = nachricht.get("role")
            inhalt = nachricht.get("content", "")
            if rolle == "system":
                if str(inhalt).strip():
                    system_teile.append(str(inhalt))
            elif rolle == "user":
                if str(inhalt).strip():
                    ergebnis.append({"role": "user", "content": str(inhalt)})
            elif rolle == "assistant":
                if nachricht.get("_native") is not None:
                    # Unveränderte Antwortblöcke des Modells (inkl. Thinking-Blöcke) zurückgeben.
                    ergebnis.append({"role": "assistant", "content": nachricht["_native"]})
                    continue
                bloecke: list[dict[str, Any]] = []
                if str(inhalt).strip():
                    bloecke.append({"type": "text", "text": str(inhalt)})
                for aufruf in nachricht.get("tool_calls") or []:
                    funktion = aufruf.get("function", {})
                    argumente = funktion.get("arguments", {})
                    bloecke.append({
                        "type": "tool_use", "id": aufruf["id"], "name": funktion.get("name", ""),
                        "input": argumente if isinstance(argumente, dict) else {},
                    })
                if bloecke:
                    ergebnis.append({"role": "assistant", "content": bloecke})
            elif rolle == "tool":
                block = {"type": "tool_result", "tool_use_id": nachricht["tool_call_id"], "content": str(inhalt)}
                # Alle Ergebnisse eines Zuges gehören in EINE user-Nachricht.
                if ergebnis and ergebnis[-1]["role"] == "user" and isinstance(ergebnis[-1]["content"], list) \
                        and all(b.get("type") == "tool_result" for b in ergebnis[-1]["content"]):
                    ergebnis[-1]["content"].append(block)
                else:
                    ergebnis.append({"role": "user", "content": [block]})
        while ergebnis and ergebnis[0]["role"] != "user":
            ergebnis.pop(0)  # die API verlangt eine user-Nachricht am Anfang
        return "\n\n".join(system_teile), ergebnis

    # ------------------------------------------------------------------ Chat
    def chat(
        self,
        modell: str,
        nachrichten: list[Nachricht],
        *,
        werkzeuge: list[dict[str, Any]] | None = None,
        optionen: dict[str, Any] | None = None,
        on_token: TokenCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ChatErgebnis:
        client = self._hole_client()
        system, messages = self.nachrichten_umwandeln(nachrichten)
        if not messages:
            raise ProviderFehler("ungueltige_anfrage", "Die Anfrage enthält keine Nutzernachricht.")
        parameter: dict[str, Any] = {
            "model": modell,
            "max_tokens": min(_STREAM_MAX_TOKENS, self._max_ausgabe.get(modell, _STREAM_MAX_TOKENS)),
            "messages": messages,
        }
        if system:
            parameter["system"] = system
        tools = self.werkzeuge_umwandeln(werkzeuge)
        if tools:
            parameter["tools"] = tools

        mit_fallback = self._ablehnungs_fallback and modell.startswith(_FALLBACK_MODELLE)
        try:
            if mit_fallback:
                try:
                    antwort = self._streamen(
                        client.beta.messages, {**parameter, "betas": [_FALLBACK_BETA], "fallbacks": "default"},
                        on_token, cancel_event,
                    )
                except Exception as exc:
                    if type(exc).__name__ != "BadRequestError":
                        raise
                    # Konto/Modell kennt den Fallback-Parameter nicht: einmal ohne wiederholen.
                    log.warning("Ablehnungs-Fallback wurde abgelehnt, sende ohne: %s", exc)
                    antwort = self._streamen(client.messages, parameter, on_token, cancel_event)
            else:
                antwort = self._streamen(client.messages, parameter, on_token, cancel_event)
        except ProviderFehler:
            raise
        except Exception as exc:
            raise self._fehler_uebersetzen(exc) from exc
        return self._ergebnis(antwort, modell)

    @staticmethod
    def _streamen(endpunkt: Any, parameter: dict[str, Any], on_token, cancel_event) -> Any:
        with endpunkt.stream(**parameter) as stream:
            for ereignis in stream:
                if cancel_event is not None and cancel_event.is_set():
                    raise ProviderAbgebrochen()  # der with-Block schließt die Verbindung
                if on_token is not None and getattr(ereignis, "type", "") == "text":
                    on_token(ereignis.text)
            return stream.get_final_message()

    def _ergebnis(self, antwort: Any, modell: str) -> ChatErgebnis:
        stop = getattr(antwort, "stop_reason", "") or ""
        if stop == "refusal":
            details = getattr(antwort, "stop_details", None)
            kategorie = getattr(details, "category", None)
            raise ProviderFehler(
                "abgelehnt",
                "Claude hat diese Anfrage aus Sicherheitsgründen abgelehnt"
                + (f" (Kategorie: {kategorie})." if kategorie else "."),
            )
        texte: list[str] = []
        aufrufe: list[dict[str, Any]] = []
        for block in getattr(antwort, "content", None) or []:
            art = getattr(block, "type", "")
            if art == "text":
                texte.append(block.text)
            elif art == "tool_use":
                if not isinstance(block.input, dict):
                    raise ProviderFehler("antwort", "Claude lieferte einen ungültigen Werkzeugaufruf.")
                aufrufe.append({
                    "id": block.id, "type": "function",
                    "function": {"name": block.name, "arguments": block.input},
                })
        if stop == "max_tokens" and aufrufe:
            # Ein abgeschnittener Aufruf kann als gültiges Teilobjekt ankommen – nie ausführen.
            raise ProviderFehler("antwort", "Die Antwort wurde mitten in einem Werkzeugaufruf abgeschnitten.")
        text = "".join(texte)
        nachricht: Nachricht = {"role": "assistant", "content": text, "_native": list(antwort.content)}
        if aufrufe:
            nachricht["tool_calls"] = aufrufe
        nutzung = getattr(antwort, "usage", None)
        verbrauch = None
        if nutzung is not None:
            verbrauch = Verbrauch(
                eingabe_tokens=int(getattr(nutzung, "input_tokens", 0) or 0)
                + int(getattr(nutzung, "cache_read_input_tokens", 0) or 0)
                + int(getattr(nutzung, "cache_creation_input_tokens", 0) or 0),
                ausgabe_tokens=int(getattr(nutzung, "output_tokens", 0) or 0),
            )
        return ChatErgebnis(
            text=text.strip(),
            modell=getattr(antwort, "model", None) or modell,  # bei Fallback das tatsächlich antwortende Modell
            tool_calls=aufrufe, assistant_message=nachricht, verbrauch=verbrauch, stop_grund=stop,
        )

    # ------------------------------------------------------------------ Fehler
    @staticmethod
    def _fehler_uebersetzen(exc: Exception) -> ProviderFehler:
        """SDK-Ausnahmen (spezifischste zuerst) in DLive-Fehlerarten übersetzen."""
        name = type(exc).__name__
        status = getattr(exc, "status_code", None)
        if name in {"AuthenticationError", "PermissionDeniedError"}:
            return ProviderFehler("anmeldung", "Anthropic hat den API-Schlüssel abgelehnt oder er hat keine Berechtigung.")
        if name == "NotFoundError":
            return ProviderFehler("modell_unbekannt", "Anthropic kennt dieses Modell nicht (oder es ist für das Konto nicht freigegeben).")
        if name == "RateLimitError":
            warten = None
            try:
                warten = float(exc.response.headers.get("retry-after", ""))  # type: ignore[attr-defined]
            except (AttributeError, ValueError, TypeError):
                pass
            return ProviderFehler("limit", "Anthropic: Anfragelimit erreicht.", warten_sekunden=warten)
        if name == "BadRequestError":
            return ProviderFehler("ungueltige_anfrage", f"Anthropic hat die Anfrage abgelehnt: {getattr(exc, 'message', exc)}"[:400])
        if name in {"APIConnectionError", "APITimeoutError"}:
            return ProviderFehler("nicht_erreichbar", "Anthropic ist nicht erreichbar (Netzwerk oder Zeitüberschreitung).")
        if isinstance(status, int) and status >= 500:
            return ProviderFehler("nicht_erreichbar", f"Anthropic: Serverfehler (HTTP {status}).")
        if isinstance(status, int):
            return ProviderFehler("ungueltige_anfrage", f"Anthropic: Fehler HTTP {status}.")
        return ProviderFehler("antwort", f"Unerwarteter Fehler bei Anthropic: {name}")
