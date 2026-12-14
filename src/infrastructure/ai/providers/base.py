"""Gemeinsamer Vertrag aller KI-Anbieter.

Jarvis spricht intern EIN Nachrichtenformat (das der bestehenden Ollama-Anbindung):

    {"role": "system" | "user" | "assistant" | "tool", "content": str,
     "tool_calls": [{"id": str, "type": "function",
                     "function": {"name": str, "arguments": dict}}],   # nur assistant
     "tool_call_id": str, "tool_name": str}                              # nur tool

Jeder Anbieter übersetzt dieses Format in seine API und wieder zurück. Dadurch
bleiben Chat-Schleife, Werkzeuge und GUI unabhängig vom Anbieter; ein neuer
Anbieter ist eine neue Klasse, keine Änderung am Kern.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

Nachricht = dict[str, Any]
TokenCallback = Callable[[str], None]


class ProviderFehler(RuntimeError):
    """Fehler eines KI-Anbieters mit maschinenlesbarer Art.

    art: nicht_konfiguriert | anmeldung | limit | nicht_erreichbar |
         ungueltige_anfrage | modell_unbekannt | abgelehnt | abgebrochen | antwort
    """

    def __init__(self, art: str, nachricht: str, *, warten_sekunden: float | None = None):
        super().__init__(nachricht)
        self.art = art
        self.warten_sekunden = warten_sekunden


class ProviderAbgebrochen(ProviderFehler):
    def __init__(self, nachricht: str = "Die Anfrage wurde abgebrochen."):
        super().__init__("abgebrochen", nachricht)


@dataclass(frozen=True, slots=True)
class ModellInfo:
    anbieter: str                 # Anbieter-ID, z. B. "ollama", "openai", "anthropic"
    name: str                     # Modellname beim Anbieter
    anzeige: str = ""
    lokal: bool = False
    kontext_tokens: int | None = None
    max_ausgabe_tokens: int | None = None
    werkzeuge: bool | None = None  # None = unbekannt (nichts raten)

    @property
    def referenz(self) -> str:
        """Eindeutiger Name in DLive. Ollama-Modelle behalten ihren bisherigen Namen."""
        return self.name if self.anbieter == "ollama" else f"{self.anbieter}:{self.name}"


@dataclass(frozen=True, slots=True)
class Verbrauch:
    eingabe_tokens: int = 0
    ausgabe_tokens: int = 0


@dataclass(slots=True)
class ChatErgebnis:
    text: str
    modell: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    assistant_message: Nachricht = field(default_factory=dict)
    verbrauch: Verbrauch | None = None
    stop_grund: str = ""


@dataclass(frozen=True, slots=True)
class VerbindungsStatus:
    anbieter: str
    ok: bool
    meldung: str
    modelle: int = 0


@runtime_checkable
class ChatProvider(Protocol):
    id: str
    bezeichnung: str
    lokal: bool

    def konfiguriert(self) -> bool: ...
    def modelle(self) -> list[ModellInfo]: ...
    def chat(
        self,
        modell: str,
        nachrichten: list[Nachricht],
        *,
        werkzeuge: list[dict[str, Any]] | None = None,
        optionen: dict[str, Any] | None = None,
        on_token: TokenCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ChatErgebnis: ...


def verbindung_pruefen(provider: ChatProvider) -> VerbindungsStatus:
    """Echter Probeaufruf (Modell-Liste). Kein Erfolg ohne Antwort des Anbieters."""
    if not provider.konfiguriert():
        return VerbindungsStatus(provider.id, False, "Nicht eingerichtet (Zugangsdaten fehlen).")
    try:
        modelle = provider.modelle()
    except ProviderFehler as exc:
        return VerbindungsStatus(provider.id, False, str(exc))
    return VerbindungsStatus(provider.id, True, f"Verbunden – {len(modelle)} Modell(e) verfügbar.", len(modelle))


def werkzeug_paare_bereinigen(nachrichten: list[Nachricht]) -> list[Nachricht]:
    """Entfernt verwaiste Werkzeug-Nachrichten.

    Der Verlauf wird vor dem Senden gekürzt. Dabei kann ein Werkzeugergebnis
    seinen auslösenden Aufruf verlieren (oder umgekehrt). Cloud-APIs lehnen
    solche unvollständigen Paare mit HTTP 400 ab, deshalb werden sie entfernt.
    Aufrufe ohne ID erhalten eine fortlaufende, damit Ergebnisse zuordenbar sind.
    """
    bereinigt: list[Nachricht] = []
    offene_ids: list[str] = []
    zaehler = 0
    for original in nachrichten:
        nachricht = dict(original)
        rolle = nachricht.get("role")
        if rolle == "assistant" and nachricht.get("tool_calls"):
            aufrufe = []
            for aufruf in nachricht["tool_calls"]:
                if not isinstance(aufruf, dict):
                    continue
                aufruf = dict(aufruf)
                if not isinstance(aufruf.get("id"), str) or not aufruf["id"]:
                    zaehler += 1
                    aufruf["id"] = f"call_{zaehler}"
                aufrufe.append(aufruf)
            nachricht["tool_calls"] = aufrufe
            offene_ids = [aufruf["id"] for aufruf in aufrufe]
            bereinigt.append(nachricht)
        elif rolle == "tool":
            if not offene_ids:
                continue  # Ergebnis ohne Aufruf
            call_id = nachricht.get("tool_call_id")
            if not isinstance(call_id, str) or call_id not in offene_ids:
                call_id = offene_ids[0]
            offene_ids.remove(call_id)
            nachricht["tool_call_id"] = call_id
            bereinigt.append(nachricht)
        else:
            if offene_ids:
                _unbeantwortete_aufrufe_entfernen(bereinigt, offene_ids)
                offene_ids = []
            bereinigt.append(nachricht)
    if offene_ids:
        _unbeantwortete_aufrufe_entfernen(bereinigt, offene_ids)
    return bereinigt


def _unbeantwortete_aufrufe_entfernen(bereinigt: list[Nachricht], offene_ids: list[str]) -> None:
    for index in range(len(bereinigt) - 1, -1, -1):
        nachricht = bereinigt[index]
        if nachricht.get("role") == "assistant" and nachricht.get("tool_calls"):
            verbleibend = [aufruf for aufruf in nachricht["tool_calls"] if aufruf["id"] not in offene_ids]
            if verbleibend:
                nachricht["tool_calls"] = verbleibend
                nachricht.pop("_native", None)  # passt nicht mehr zum gekürzten Stand
            elif str(nachricht.get("content", "")).strip():
                nachricht.pop("tool_calls")
                nachricht.pop("_native", None)
            else:
                # Ergebnisse dieses Aufrufs liegen direkt dahinter und müssen mit weg.
                ende = index + 1
                while ende < len(bereinigt) and bereinigt[ende].get("role") == "tool":
                    ende += 1
                del bereinigt[index:ende]
            return
