"""Zentrale Modellverwaltung: Anbieter, Katalog, Verbindungstest, Verbrauch, Routing.

Eine Instanz je angemeldetem Nutzer. Konfiguration (ohne Geheimnisse) liegt in
``<Daten>/Jarvis_Ordner/ki_konfiguration.json``; API-Schlüssel ausschließlich im
``KeyManager`` (vom Betriebssystem geschützt).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from src.infrastructure.ai.providers.anthropic_provider import AnthropicProvider
from src.infrastructure.ai.providers.base import (
    ChatErgebnis,
    ChatProvider,
    ModellInfo,
    Nachricht,
    ProviderFehler,
    TokenCallback,
    VerbindungsStatus,
    verbindung_pruefen,
)
from src.infrastructure.ai.providers.openai_compat import OPENAI_BASIS_URL, OpenAIKompatiblerProvider
from src.infrastructure.ai.routing import RoutingRichtlinie
from src.infrastructure.ai.usage_store import Preis, UsageStore
from src.infrastructure.security.secret_store import atomar_schreiben

log = logging.getLogger(__name__)

KONFIG_DATEI = "ki_konfiguration.json"
_ID_MUSTER = re.compile(r"^[a-z][a-z0-9_-]{1,30}$")
_RESERVIERT = {"ollama", "openai", "anthropic"}
# Schlüsselnamen im KeyManager (OpenAI behält den bisherigen Namen aus den Einstellungen).
SCHLUESSEL_NAMEN = {"openai": "OpenAI", "anthropic": "Anthropic"}


@dataclass(frozen=True, slots=True)
class EigenerEndpunkt:
    id: str
    name: str
    basis_url: str
    schluessel_noetig: bool = True


class ModelManager:
    def __init__(
        self,
        datenordner: Path,
        key_manager: Any,
        ollama_provider: ChatProvider | None = None,
        *,
        provider_fabriken: dict[str, Callable[..., ChatProvider]] | None = None,
    ):
        self._ordner = Path(datenordner) / "Jarvis_Ordner"
        self._keys = key_manager
        self._lock = threading.RLock()
        self._fabriken = provider_fabriken or {}
        self._konfig = self._konfig_laden()
        self._provider: dict[str, ChatProvider] = {}
        if ollama_provider is not None:
            self._provider["ollama"] = ollama_provider
        self._cloud_provider_bauen()
        self._katalog: dict[str, list[ModellInfo]] = {}
        self._katalog_fehler: dict[str, str] = {}
        self.verbrauch = UsageStore(self._ordner / "ki_nutzung.db")

    # ------------------------------------------------------------------ Konfiguration
    def _konfig_laden(self) -> dict[str, Any]:
        try:
            daten = json.loads((self._ordner / KONFIG_DATEI).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            daten = {}
        return daten if isinstance(daten, dict) else {}

    def _konfig_speichern(self) -> None:
        atomar_schreiben(self._ordner / KONFIG_DATEI, json.dumps(self._konfig, ensure_ascii=False, indent=2))

    @property
    def richtlinie(self) -> RoutingRichtlinie:
        return RoutingRichtlinie.aus_dict(self._konfig.get("routing"))

    def richtlinie_setzen(self, richtlinie: RoutingRichtlinie) -> None:
        with self._lock:
            self._konfig["routing"] = richtlinie.als_dict()
            self._konfig_speichern()

    @property
    def bevorzugtes_modell(self) -> str:
        """Vom Nutzer in „KI einrichten“ gewähltes lokales Modell für Jarvis ('' = automatisch, E41)."""
        wert = self._konfig.get("bevorzugtes_modell")
        return wert if isinstance(wert, str) else ""

    def bevorzugtes_modell_setzen(self, name: str) -> None:
        with self._lock:
            if name:
                self._konfig["bevorzugtes_modell"] = name.strip()
            else:
                self._konfig.pop("bevorzugtes_modell", None)
            self._konfig_speichern()

    def preis(self, referenz: str) -> Preis | None:
        eintrag = (self._konfig.get("preise") or {}).get(referenz)
        try:
            return Preis(float(eintrag["eingabe"]), float(eintrag["ausgabe"]))
        except (TypeError, KeyError, ValueError):
            return None

    def preis_setzen(self, referenz: str, eingabe_usd_je_million: float, ausgabe_usd_je_million: float) -> None:
        if eingabe_usd_je_million < 0 or ausgabe_usd_je_million < 0:
            raise ValueError("Preise dürfen nicht negativ sein")
        with self._lock:
            self._konfig.setdefault("preise", {})[referenz] = {
                "eingabe": eingabe_usd_je_million, "ausgabe": ausgabe_usd_je_million,
            }
            self._konfig_speichern()

    def eigene_endpunkte(self) -> list[EigenerEndpunkt]:
        ergebnis = []
        for roh in self._konfig.get("eigene_endpunkte") or []:
            if isinstance(roh, dict) and _ID_MUSTER.match(str(roh.get("id", ""))) and roh.get("basis_url"):
                ergebnis.append(EigenerEndpunkt(
                    id=roh["id"], name=str(roh.get("name") or roh["id"]),
                    basis_url=str(roh["basis_url"]), schluessel_noetig=bool(roh.get("schluessel_noetig", True)),
                ))
        return ergebnis

    def eigenen_endpunkt_speichern(self, endpunkt: EigenerEndpunkt) -> None:
        if not _ID_MUSTER.match(endpunkt.id) or endpunkt.id in _RESERVIERT:
            raise ValueError("Die Kennung braucht 2–31 Zeichen (a–z, 0–9, -, _) und darf kein Standardanbieter sein.")
        if not endpunkt.basis_url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
            raise ValueError("Die Basis-URL muss mit https:// beginnen (http nur für localhost).")
        with self._lock:
            andere = [e for e in self._konfig.get("eigene_endpunkte") or [] if e.get("id") != endpunkt.id]
            andere.append({"id": endpunkt.id, "name": endpunkt.name, "basis_url": endpunkt.basis_url,
                           "schluessel_noetig": endpunkt.schluessel_noetig})
            self._konfig["eigene_endpunkte"] = andere
            self._konfig_speichern()
            self._cloud_provider_bauen()

    def eigenen_endpunkt_entfernen(self, endpunkt_id: str) -> None:
        with self._lock:
            self._konfig["eigene_endpunkte"] = [
                e for e in self._konfig.get("eigene_endpunkte") or [] if e.get("id") != endpunkt_id
            ]
            self._konfig_speichern()
            self._keys.set_key(endpunkt_id, "")
            self._provider.pop(endpunkt_id, None)
            self._katalog.pop(endpunkt_id, None)

    # ------------------------------------------------------------------ Anbieter
    def _cloud_provider_bauen(self) -> None:
        openai_fabrik = self._fabriken.get("openai", OpenAIKompatiblerProvider)
        anthropic_fabrik = self._fabriken.get("anthropic", AnthropicProvider)
        self._provider["openai"] = openai_fabrik(
            lambda: self._keys.get_key(SCHLUESSEL_NAMEN["openai"]),
            anbieter_id="openai", bezeichnung="OpenAI", basis_url=OPENAI_BASIS_URL,
        )
        self._provider["anthropic"] = anthropic_fabrik(
            lambda: self._keys.get_key(SCHLUESSEL_NAMEN["anthropic"]),
            ablehnungs_fallback=bool(self._konfig.get("anthropic_ablehnungs_fallback", True)),
        )
        for endpunkt in self.eigene_endpunkte():
            self._provider[endpunkt.id] = openai_fabrik(
                lambda eid=endpunkt.id: self._keys.get_key(eid),
                anbieter_id=endpunkt.id, bezeichnung=endpunkt.name, basis_url=endpunkt.basis_url,
                schluessel_noetig=endpunkt.schluessel_noetig,
            )

    def anbieter(self) -> list[ChatProvider]:
        return list(self._provider.values())

    def anbieter_fuer(self, anbieter_id: str) -> ChatProvider:
        try:
            return self._provider[anbieter_id]
        except KeyError as exc:
            raise ProviderFehler("nicht_konfiguriert", f"Unbekannter KI-Anbieter: {anbieter_id}") from exc

    def schluessel_name(self, anbieter_id: str) -> str:
        return SCHLUESSEL_NAMEN.get(anbieter_id, anbieter_id)

    def schluessel_setzen(self, anbieter_id: str, schluessel: str) -> None:
        self._keys.set_key(self.schluessel_name(anbieter_id), schluessel)
        self._katalog.pop(anbieter_id, None)

    def verbindung_pruefen(self, anbieter_id: str) -> VerbindungsStatus:
        status = verbindung_pruefen(self.anbieter_fuer(anbieter_id))
        if status.ok:
            self.katalog_aktualisieren(nur=anbieter_id)
        return status

    # ------------------------------------------------------------------ Referenzen
    def zerlegen(self, referenz: str) -> tuple[str, str]:
        """``"anthropic:claude-…"`` → ("anthropic", "claude-…"); alles andere ist ein Ollama-Modell.

        Ollama-Namen enthalten selbst Doppelpunkte (``qwen2.5-coder:latest``), deshalb
        zählt ein Präfix nur, wenn es ein bekannter Cloud-Anbieter ist.
        """
        praefix, trenner, rest = referenz.partition(":")
        if trenner and rest and praefix in self._provider and praefix != "ollama":
            return praefix, rest
        return "ollama", referenz

    def ist_cloud(self, referenz: str | None) -> bool:
        return bool(referenz) and self.zerlegen(referenz)[0] != "ollama"

    # ------------------------------------------------------------------ Katalog
    def katalog_aktualisieren(self, nur: str | None = None) -> None:
        for anbieter_id, provider in list(self._provider.items()):
            if nur is not None and anbieter_id != nur:
                continue
            if not provider.konfiguriert():
                self._katalog.pop(anbieter_id, None)
                self._katalog_fehler.pop(anbieter_id, None)
                continue
            try:
                self._katalog[anbieter_id] = provider.modelle()
                self._katalog_fehler.pop(anbieter_id, None)
            except ProviderFehler as exc:
                self._katalog[anbieter_id] = []
                self._katalog_fehler[anbieter_id] = str(exc)

    def katalog(self, *, nur_cloud: bool = False) -> list[ModellInfo]:
        return [
            modell for anbieter_id, modelle in self._katalog.items() for modell in modelle
            if not (nur_cloud and anbieter_id == "ollama")
        ]

    def katalog_fehler(self) -> dict[str, str]:
        return dict(self._katalog_fehler)

    def cloud_referenzen(self) -> frozenset[str]:
        """Cloud-Modelle, die für das Routing in Frage kommen.

        Ist der Katalog eines eingerichteten Anbieters noch nicht geladen, gilt ein in
        der Richtlinie eingetragenes Modell dieses Anbieters als verfügbar – der Aufruf
        selbst meldet dann einen klaren Fehler, falls es das Modell nicht gibt.
        """
        referenzen = {modell.referenz for modell in self.katalog(nur_cloud=True)}
        richtlinie = self.richtlinie
        for wunsch in (richtlinie.schnell_modell, richtlinie.stark_modell):
            if wunsch and self.ist_cloud(wunsch):
                anbieter_id = self.zerlegen(wunsch)[0]
                if anbieter_id not in self._katalog and self._provider[anbieter_id].konfiguriert():
                    referenzen.add(wunsch)
        return frozenset(referenzen)

    # ------------------------------------------------------------------ Chat
    def chat(
        self,
        referenz: str,
        nachrichten: list[Nachricht],
        *,
        werkzeuge: list[dict[str, Any]] | None = None,
        optionen: dict[str, Any] | None = None,
        on_token: TokenCallback | None = None,
        cancel_event: threading.Event | None = None,
        aufgabe: str = "",
    ) -> ChatErgebnis:
        anbieter_id, modell = self.zerlegen(referenz)
        provider = self.anbieter_fuer(anbieter_id)
        start = time.monotonic()
        try:
            ergebnis = provider.chat(
                modell, nachrichten, werkzeuge=werkzeuge, optionen=optionen,
                on_token=on_token, cancel_event=cancel_event,
            )
        except ProviderFehler as exc:
            self._erfassen(anbieter_id, modell, aufgabe, start, erfolg=False, fehlerart=exc.art)
            raise
        verbrauch = ergebnis.verbrauch
        self._erfassen(
            anbieter_id, modell, aufgabe, start, erfolg=True,
            eingabe=verbrauch.eingabe_tokens if verbrauch else 0,
            ausgabe=verbrauch.ausgabe_tokens if verbrauch else 0,
            preis=self.preis(referenz),
        )
        return ergebnis

    def _erfassen(self, anbieter_id, modell, aufgabe, start, *, erfolg, fehlerart="", eingabe=0, ausgabe=0, preis=None):
        try:
            self.verbrauch.erfassen(
                anbieter=anbieter_id, modell=modell, aufgabe=aufgabe, eingabe_tokens=eingabe,
                ausgabe_tokens=ausgabe, dauer_ms=int((time.monotonic() - start) * 1000),
                erfolg=erfolg, fehlerart=fehlerart, preis=preis,
            )
        except Exception:  # Statistik darf nie eine Antwort verhindern
            log.exception("KI-Verbrauch konnte nicht protokolliert werden")
