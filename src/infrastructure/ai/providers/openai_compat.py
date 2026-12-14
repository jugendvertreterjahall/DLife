"""OpenAI und OpenAI-kompatible Endpunkte (Chat Completions über HTTP).

Deckt die OpenAI-API sowie Dienste mit gleicher Schnittstelle ab (eigene
Basis-URL, z. B. ein selbst gehosteter Inferenz-Server). Bewusst ohne SDK: Die
einzige Abhängigkeit ist ``requests``, das DLive ohnehin nutzt.

Nicht live geprüft: Ohne API-Schlüssel konnte gegen keinen echten Endpunkt
getestet werden. Abgedeckt ist das Verhalten durch Tests mit nachgestellten
HTTP-Antworten (tests/test_ki_anbieter.py).
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

import requests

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

OPENAI_BASIS_URL = "https://api.openai.com/v1"
_MAX_VERSUCHE = 3
_MAX_WARTEN = 20.0


class OpenAIKompatiblerProvider:
    lokal = False

    def __init__(
        self,
        schluessel_quelle: Callable[[], str],
        *,
        anbieter_id: str = "openai",
        bezeichnung: str = "OpenAI",
        basis_url: str = OPENAI_BASIS_URL,
        session: requests.Session | None = None,
        timeout: float = 300.0,
        schlafen: Callable[[float], None] = time.sleep,
        schluessel_noetig: bool = True,
    ):
        self.id = anbieter_id
        self.bezeichnung = bezeichnung
        self.basis_url = basis_url.rstrip("/")
        self._schluessel = schluessel_quelle
        self._session = session or requests.Session()
        self._timeout = timeout
        self._schlafen = schlafen
        self._schluessel_noetig = schluessel_noetig

    # ------------------------------------------------------------------ Verwaltung
    def konfiguriert(self) -> bool:
        return bool(self._schluessel()) or not self._schluessel_noetig

    def _kopfzeilen(self) -> dict[str, str]:
        schluessel = self._schluessel()
        if not schluessel and self._schluessel_noetig:
            raise ProviderFehler("nicht_konfiguriert", f"Für {self.bezeichnung} ist kein API-Schlüssel hinterlegt.")
        kopf = {"Content-Type": "application/json"}
        if schluessel:
            kopf["Authorization"] = f"Bearer {schluessel}"
        return kopf

    def modelle(self) -> list[ModellInfo]:
        antwort = self._anfrage("GET", "/models")
        try:
            daten = antwort.json().get("data", [])
        except ValueError as exc:
            raise ProviderFehler("antwort", f"{self.bezeichnung} lieferte keine gültige Modell-Liste.") from exc
        namen = sorted({str(e.get("id")) for e in daten if isinstance(e, dict) and e.get("id")})
        return [ModellInfo(anbieter=self.id, name=name, anzeige=name) for name in namen]

    # ------------------------------------------------------------------ HTTP
    def _anfrage(self, methode: str, pfad: str, *, cancel_event: threading.Event | None = None, **kwargs: Any):
        kopf = self._kopfzeilen()
        letzter: ProviderFehler | None = None
        for versuch in range(_MAX_VERSUCHE):
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderAbgebrochen()
            try:
                antwort = self._session.request(
                    methode, f"{self.basis_url}{pfad}", headers=kopf, timeout=(10, self._timeout), **kwargs
                )
            except requests.RequestException as exc:
                # Die Ausnahme kann die URL enthalten, nie aber den Schlüssel (steht im Header).
                letzter = ProviderFehler("nicht_erreichbar", f"{self.bezeichnung} ist nicht erreichbar: {type(exc).__name__}")
            else:
                if antwort.status_code < 400:
                    return antwort
                letzter = self._fehler_aus_antwort(antwort)
                antwort.close()
                if letzter.art not in {"limit", "nicht_erreichbar"}:
                    raise letzter
            if versuch + 1 < _MAX_VERSUCHE:
                warten = letzter.warten_sekunden if letzter.warten_sekunden is not None else 1.5 * (2 ** versuch)
                if warten > _MAX_WARTEN:
                    raise letzter  # so lange blockiert DLive die Oberfläche nicht
                self._schlafen(warten)
        raise letzter  # type: ignore[misc]

    def _fehler_aus_antwort(self, antwort: requests.Response) -> ProviderFehler:
        try:
            fehler = antwort.json().get("error", {})
            detail = fehler.get("message") if isinstance(fehler, dict) else str(fehler)
        except ValueError:
            detail = ""
        detail = (detail or "").strip()[:300]
        status = antwort.status_code
        if status in (401, 403):
            return ProviderFehler("anmeldung", f"{self.bezeichnung} hat den API-Schlüssel abgelehnt (HTTP {status}).")
        if status == 404:
            return ProviderFehler("modell_unbekannt", f"{self.bezeichnung}: Modell oder Endpunkt nicht gefunden. {detail}")
        if status == 429:
            try:
                warten = float(antwort.headers.get("Retry-After", ""))
            except ValueError:
                warten = None
            return ProviderFehler("limit", f"{self.bezeichnung}: Anfragelimit erreicht. {detail}", warten_sekunden=warten)
        if status >= 500:
            return ProviderFehler("nicht_erreichbar", f"{self.bezeichnung}: Serverfehler (HTTP {status}).")
        return ProviderFehler("ungueltige_anfrage", f"{self.bezeichnung} hat die Anfrage abgelehnt (HTTP {status}). {detail}")

    # ------------------------------------------------------------------ Chat
    @staticmethod
    def nachrichten_umwandeln(nachrichten: list[Nachricht]) -> list[dict[str, Any]]:
        ergebnis: list[dict[str, Any]] = []
        for nachricht in werkzeug_paare_bereinigen(nachrichten):
            rolle = nachricht.get("role")
            inhalt = nachricht.get("content", "")
            if rolle == "assistant" and nachricht.get("tool_calls"):
                ergebnis.append({
                    "role": "assistant",
                    "content": inhalt or None,
                    "tool_calls": [
                        {
                            "id": aufruf["id"], "type": "function",
                            "function": {
                                "name": aufruf.get("function", {}).get("name", ""),
                                "arguments": _als_json_text(aufruf.get("function", {}).get("arguments", {})),
                            },
                        }
                        for aufruf in nachricht["tool_calls"]
                    ],
                })
            elif rolle == "tool":
                ergebnis.append({"role": "tool", "tool_call_id": nachricht["tool_call_id"], "content": str(inhalt)})
            elif rolle in {"system", "user", "assistant"}:
                ergebnis.append({"role": rolle, "content": str(inhalt)})
        return ergebnis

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
        streamen = on_token is not None or cancel_event is not None
        nutzlast: dict[str, Any] = {"model": modell, "messages": self.nachrichten_umwandeln(nachrichten)}
        if werkzeuge:
            nutzlast["tools"] = werkzeuge
        if streamen:
            nutzlast["stream"] = True
            nutzlast["stream_options"] = {"include_usage": True}
        antwort = self._anfrage("POST", "/chat/completions", cancel_event=cancel_event, json=nutzlast, stream=streamen)
        try:
            if streamen:
                text, aufrufe, verbrauch, stop = self._stream_lesen(antwort, on_token, cancel_event)
            else:
                text, aufrufe, verbrauch, stop = self._antwort_lesen(antwort)
        finally:
            antwort.close()
        nachricht: Nachricht = {"role": "assistant", "content": text}
        if aufrufe:
            nachricht["tool_calls"] = aufrufe
        return ChatErgebnis(text=text.strip(), modell=modell, tool_calls=aufrufe,
                            assistant_message=nachricht, verbrauch=verbrauch, stop_grund=stop)

    def _antwort_lesen(self, antwort: requests.Response):
        try:
            daten = antwort.json()
            wahl = daten["choices"][0]
            nachricht = wahl["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderFehler("antwort", f"{self.bezeichnung} lieferte eine unerwartete Antwort.") from exc
        aufrufe = [_aufruf_normalisieren(a) for a in nachricht.get("tool_calls") or [] if isinstance(a, dict)]
        return (
            str(nachricht.get("content") or ""),
            [a for a in aufrufe if a is not None],
            _verbrauch(daten.get("usage")),
            str(wahl.get("finish_reason") or ""),
        )

    def _stream_lesen(self, antwort: requests.Response, on_token, cancel_event):
        teile: list[str] = []
        roh_aufrufe: dict[int, dict[str, Any]] = {}
        verbrauch: Verbrauch | None = None
        stop = ""
        try:
            for zeile in antwort.iter_lines(decode_unicode=True):
                if cancel_event is not None and cancel_event.is_set():
                    raise ProviderAbgebrochen()
                if isinstance(zeile, bytes):
                    zeile = zeile.decode("utf-8", errors="replace")
                if not zeile or not zeile.startswith("data:"):
                    continue
                daten_text = zeile[5:].strip()
                if daten_text == "[DONE]":
                    break
                try:
                    stueck = json.loads(daten_text)
                except json.JSONDecodeError as exc:
                    raise ProviderFehler("antwort", f"{self.bezeichnung} lieferte ungültige Streaming-Daten.") from exc
                if stueck.get("usage"):
                    verbrauch = _verbrauch(stueck["usage"])
                for wahl in stueck.get("choices") or []:
                    delta = wahl.get("delta") or {}
                    fragment = delta.get("content")
                    if fragment:
                        teile.append(fragment)
                        if on_token is not None:
                            on_token(fragment)
                    for teil in delta.get("tool_calls") or []:
                        ziel = roh_aufrufe.setdefault(int(teil.get("index", 0)), {"id": "", "name": "", "arguments": ""})
                        ziel["id"] = teil.get("id") or ziel["id"]
                        funktion = teil.get("function") or {}
                        ziel["name"] += funktion.get("name") or ""
                        ziel["arguments"] += funktion.get("arguments") or ""
                    stop = wahl.get("finish_reason") or stop
        except requests.RequestException as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderAbgebrochen() from exc
            raise ProviderFehler("nicht_erreichbar", f"Verbindung zu {self.bezeichnung} ist abgebrochen.") from exc
        aufrufe = []
        for index in sorted(roh_aufrufe):
            roh = roh_aufrufe[index]
            normal = _aufruf_normalisieren(
                {"id": roh["id"], "function": {"name": roh["name"], "arguments": roh["arguments"]}}
            )
            if normal is None:
                raise ProviderFehler("antwort", f"{self.bezeichnung} lieferte einen unvollständigen Werkzeugaufruf.")
            aufrufe.append(normal)
        return "".join(teile), aufrufe, verbrauch, stop


def _als_json_text(argumente: Any) -> str:
    return argumente if isinstance(argumente, str) else json.dumps(argumente or {}, ensure_ascii=False)


def _aufruf_normalisieren(aufruf: dict[str, Any]) -> dict[str, Any] | None:
    """API-Form (Argumente als JSON-Text) → internes Format (Argumente als dict)."""
    funktion = aufruf.get("function") or {}
    name = funktion.get("name")
    argumente = funktion.get("arguments", {})
    if isinstance(argumente, str):
        try:
            argumente = json.loads(argumente) if argumente.strip() else {}
        except json.JSONDecodeError:
            return None
    if not isinstance(name, str) or not name or not isinstance(argumente, dict):
        return None
    return {"id": aufruf.get("id") or "", "type": "function", "function": {"name": name, "arguments": argumente}}


def _verbrauch(roh: Any) -> Verbrauch | None:
    if not isinstance(roh, dict):
        return None
    return Verbrauch(
        eingabe_tokens=int(roh.get("prompt_tokens") or 0),
        ausgabe_tokens=int(roh.get("completion_tokens") or 0),
    )
