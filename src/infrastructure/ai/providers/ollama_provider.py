"""Lokale Modelle über die bestehende Ollama-Anbindung."""
from __future__ import annotations

import threading
from typing import Any

from src.infrastructure.ai.model_registry import OllamaModelRegistry
from src.infrastructure.ai.ollama_client import OllamaCancelled, OllamaClient, OllamaError
from src.infrastructure.ai.providers.base import (
    ChatErgebnis,
    ModellInfo,
    Nachricht,
    ProviderAbgebrochen,
    ProviderFehler,
    TokenCallback,
    Verbrauch,
)


class OllamaProvider:
    id = "ollama"
    bezeichnung = "Ollama (lokal)"
    lokal = True

    def __init__(self, client: OllamaClient, registry: OllamaModelRegistry | None = None):
        self.client = client
        self.registry = registry or OllamaModelRegistry(client)

    def konfiguriert(self) -> bool:
        return True  # braucht keine Zugangsdaten; Erreichbarkeit zeigt der Verbindungstest

    def modelle(self) -> list[ModellInfo]:
        try:
            eintraege = self.registry.refresh()
        except OllamaError as exc:
            raise ProviderFehler(
                "nicht_erreichbar",
                f"Ollama ist unter {self.client.base_url} nicht erreichbar. Läuft der Ollama-Dienst?",
            ) from exc
        return [
            ModellInfo(
                anbieter=self.id, name=eintrag.name, anzeige=eintrag.name, lokal=True,
                kontext_tokens=eintrag.context_length,
                werkzeuge=("tools" in eintrag.ollama_capabilities) if eintrag.ollama_capabilities else None,
            )
            for eintrag in eintraege
        ]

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
        sauber = [{k: v for k, v in nachricht.items() if not k.startswith("_")} for nachricht in nachrichten]
        try:
            antwort = self.client.chat(
                modell, sauber, tools=werkzeuge, options=optionen,
                stream=on_token is not None or cancel_event is not None,
                on_token=on_token, cancel_event=cancel_event,
            )
        except OllamaCancelled as exc:
            raise ProviderAbgebrochen() from exc
        except OllamaError as exc:
            raise ProviderFehler("nicht_erreichbar", str(exc)) from exc
        nachricht = antwort.get("message", {})
        if not isinstance(nachricht, dict):
            raise ProviderFehler("antwort", "Ollama hat keine Assistentennachricht geliefert.")
        aufrufe = [a for a in nachricht.get("tool_calls", []) if isinstance(a, dict)] \
            if isinstance(nachricht.get("tool_calls"), list) else []
        return ChatErgebnis(
            text=str(nachricht.get("content", "")).strip(),
            modell=modell,
            tool_calls=aufrufe,
            assistant_message=nachricht,
            verbrauch=Verbrauch(
                eingabe_tokens=int(antwort.get("prompt_eval_count") or 0),
                ausgabe_tokens=int(antwort.get("eval_count") or 0),
            ),
            stop_grund=str(antwort.get("done_reason", "")),
        )
