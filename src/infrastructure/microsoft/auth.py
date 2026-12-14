"""Anmeldung bei Microsoft Entra ID (OAuth 2.0, Device-Code-Flow).

Warum Device-Code: DLive ist eine Desktop-App ohne eigenen Server. Der Nutzer
meldet sich im Browser bei Microsoft an (inklusive MFA); DLive sieht nie ein
Passwort und erhält nur zeitlich begrenzte Token. Es wird kein Client-Secret
benötigt („öffentlicher Client“).

Voraussetzung, die DLive nicht abnehmen kann: eine App-Registrierung in Entra ID
(Azure-Portal → App-Registrierungen) mit aktivierten „öffentlichen Clientflows“.
Deren Anwendungs-ID (Client-ID) trägt der Nutzer in DLive ein. Schritt-für-
Schritt-Anleitung: docs/MICROSOFT_365.md.

Token liegen ausschließlich im ``SecretStore`` (vom Betriebssystem geschützt).
Nicht live geprüft: ohne Client-ID/Konto nur gegen nachgestellte Antworten getestet.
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

import requests

from src.infrastructure.security.secret_store import SecretStore, atomar_schreiben

log = logging.getLogger(__name__)

LOGIN_HOST = "https://login.microsoftonline.com"
TOKEN_SCHLUESSEL = "microsoft/token"
KONFIG_ORDNER = "Microsoft_Ordner"
KONFIG_DATEI = "konfiguration.json"

#: Delegierte Berechtigungen, die ein normales Konto selbst erteilen kann.
SCOPES_BASIS = (
    "offline_access", "User.Read", "Mail.ReadWrite", "Mail.Send",
    "Calendars.ReadWrite", "Contacts.Read",
)
#: Teams: Übersicht und eigene Chats. Kanalnachrichten (ChannelMessage.Read.All)
#: verlangen in den meisten Organisationen die Zustimmung eines Administrators
#: und werden deshalb getrennt angefordert.
SCOPES_TEAMS = ("Team.ReadBasic.All", "Channel.ReadBasic.All", "Chat.Read")
SCOPE_KANALNACHRICHTEN = "ChannelMessage.Read.All"

_GUID = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
_TENANT = re.compile(r"^(common|organizations|consumers|[0-9a-fA-F-]{36}|[A-Za-z0-9.-]+\.[A-Za-z]{2,})$")


class MicrosoftAuthFehler(RuntimeError):
    def __init__(self, art: str, nachricht: str):
        super().__init__(nachricht)
        self.art = art   # nicht_eingerichtet | nicht_angemeldet | abgelehnt | abgelaufen | abgebrochen | netzwerk | antwort


@dataclass(frozen=True, slots=True)
class MicrosoftKonfig:
    client_id: str = ""
    tenant: str = "common"
    teams: bool = False
    kanalnachrichten: bool = False

    @property
    def eingerichtet(self) -> bool:
        return bool(_GUID.match(self.client_id))

    def scopes(self) -> tuple[str, ...]:
        scopes = list(SCOPES_BASIS)
        if self.teams:
            scopes += SCOPES_TEAMS
            if self.kanalnachrichten:
                scopes.append(SCOPE_KANALNACHRICHTEN)
        return tuple(scopes)


def konfig_laden(datenordner: Path) -> MicrosoftKonfig:
    try:
        daten = json.loads((Path(datenordner) / KONFIG_ORDNER / KONFIG_DATEI).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return MicrosoftKonfig()
    if not isinstance(daten, dict):
        return MicrosoftKonfig()
    tenant = str(daten.get("tenant") or "common")
    return MicrosoftKonfig(
        client_id=str(daten.get("client_id") or ""),
        tenant=tenant if _TENANT.match(tenant) else "common",
        teams=bool(daten.get("teams")), kanalnachrichten=bool(daten.get("kanalnachrichten")),
    )


def konfig_speichern(datenordner: Path, konfig: MicrosoftKonfig) -> None:
    if konfig.client_id and not _GUID.match(konfig.client_id):
        raise ValueError("Die Client-ID muss eine GUID sein (Format 00000000-0000-0000-0000-000000000000).")
    if not _TENANT.match(konfig.tenant):
        raise ValueError("Mandant: „common“, „organizations“, „consumers“, eine Mandanten-ID oder eine Domain.")
    atomar_schreiben(
        Path(datenordner) / KONFIG_ORDNER / KONFIG_DATEI,
        json.dumps({"client_id": konfig.client_id, "tenant": konfig.tenant,
                    "teams": konfig.teams, "kanalnachrichten": konfig.kanalnachrichten}, indent=2),
    )


@dataclass(frozen=True, slots=True)
class GeraeteCode:
    user_code: str
    verification_uri: str
    device_code: str
    intervall: float
    gueltig_sekunden: float
    hinweis: str


class MicrosoftAuth:
    def __init__(
        self,
        konfig: MicrosoftKonfig,
        store: SecretStore,
        *,
        session: requests.Session | None = None,
        uhr: Callable[[], float] = time.time,
        schlafen: Callable[[float], None] = time.sleep,
    ):
        self.konfig = konfig
        self._store = store
        self._session = session or requests.Session()
        self._uhr = uhr
        self._schlafen = schlafen
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ Zustand
    def _token(self) -> dict[str, Any]:
        roh = self._store.get(TOKEN_SCHLUESSEL)
        if not roh:
            return {}
        try:
            daten = json.loads(roh)
        except json.JSONDecodeError:
            return {}
        return daten if isinstance(daten, dict) and daten.get("client_id") == self.konfig.client_id else {}

    @property
    def angemeldet(self) -> bool:
        token = self._token()
        return bool(token.get("refresh_token") or token.get("access_token"))

    def erteilte_scopes(self) -> frozenset[str]:
        return frozenset(str(self._token().get("scope", "")).split())

    def abmelden(self) -> None:
        """Entfernt die lokal gespeicherten Token. (Die Zustimmung selbst verwaltet der Nutzer bei Microsoft.)"""
        with self._lock:
            self._store.delete(TOKEN_SCHLUESSEL)

    # ------------------------------------------------------------------ HTTP
    def _url(self, endpunkt: str) -> str:
        return f"{LOGIN_HOST}/{self.konfig.tenant}/oauth2/v2.0/{endpunkt}"

    def _post(self, endpunkt: str, daten: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if not self.konfig.eingerichtet:
            raise MicrosoftAuthFehler("nicht_eingerichtet", "Es ist noch keine gültige Client-ID hinterlegt.")
        try:
            antwort = self._session.post(self._url(endpunkt), data=daten, timeout=30)
        except requests.RequestException as exc:
            raise MicrosoftAuthFehler("netzwerk", f"Microsoft-Anmeldung nicht erreichbar ({type(exc).__name__}).") from exc
        try:
            inhalt = antwort.json()
        except ValueError as exc:
            raise MicrosoftAuthFehler("antwort", f"Unerwartete Antwort der Microsoft-Anmeldung (HTTP {antwort.status_code}).") from exc
        return antwort.status_code, inhalt if isinstance(inhalt, dict) else {}

    # ------------------------------------------------------------------ Device-Code-Flow
    def device_code_starten(self) -> GeraeteCode:
        status, daten = self._post("devicecode", {"client_id": self.konfig.client_id, "scope": " ".join(self.konfig.scopes())})
        if status != 200 or "device_code" not in daten:
            raise MicrosoftAuthFehler("antwort", _fehlertext(daten, "Die Anmeldung konnte nicht gestartet werden."))
        return GeraeteCode(
            user_code=str(daten.get("user_code", "")),
            verification_uri=str(daten.get("verification_uri", "https://microsoft.com/devicelogin")),
            device_code=str(daten["device_code"]),
            intervall=float(daten.get("interval", 5)),
            gueltig_sekunden=float(daten.get("expires_in", 900)),
            hinweis=str(daten.get("message", "")),
        )

    def device_code_abschliessen(self, code: GeraeteCode, cancel_event: threading.Event | None = None) -> None:
        """Wartet, bis der Nutzer im Browser zugestimmt hat, und speichert die Token."""
        intervall = max(1.0, code.intervall)
        ende = self._uhr() + code.gueltig_sekunden
        while self._uhr() < ende:
            if cancel_event is not None and cancel_event.is_set():
                raise MicrosoftAuthFehler("abgebrochen", "Die Anmeldung wurde abgebrochen.")
            self._schlafen(intervall)
            status, daten = self._post("token", {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": self.konfig.client_id, "device_code": code.device_code,
            })
            if status == 200 and daten.get("access_token"):
                self._token_speichern(daten)
                return
            fehler = daten.get("error")
            if fehler == "authorization_pending":
                continue
            if fehler == "slow_down":
                intervall += 5
                continue
            if fehler == "authorization_declined":
                raise MicrosoftAuthFehler("abgelehnt", "Die Anmeldung wurde im Browser abgelehnt.")
            if fehler == "expired_token":
                break
            raise MicrosoftAuthFehler("antwort", _fehlertext(daten, "Die Anmeldung ist fehlgeschlagen."))
        raise MicrosoftAuthFehler("abgelaufen", "Der Anmeldecode ist abgelaufen. Bitte die Anmeldung neu starten.")

    def _token_speichern(self, daten: dict[str, Any], alter_refresh: str = "") -> None:
        token = {
            "client_id": self.konfig.client_id,
            "access_token": daten["access_token"],
            "refresh_token": daten.get("refresh_token") or alter_refresh,
            "expires_at": self._uhr() + float(daten.get("expires_in", 3600)),
            "scope": daten.get("scope", ""),
        }
        with self._lock:
            self._store.set(TOKEN_SCHLUESSEL, json.dumps(token))

    # ------------------------------------------------------------------ Token für die API
    def zugriffstoken(self, *, erzwinge_erneuerung: bool = False) -> str:
        with self._lock:
            token = self._token()
            if not token:
                raise MicrosoftAuthFehler("nicht_angemeldet", "Nicht bei Microsoft angemeldet.")
            if not erzwinge_erneuerung and token.get("access_token") and float(token.get("expires_at", 0)) - self._uhr() > 120:
                return token["access_token"]
            refresh = token.get("refresh_token")
            if not refresh:
                raise MicrosoftAuthFehler("nicht_angemeldet", "Die Microsoft-Sitzung ist abgelaufen. Bitte neu anmelden.")
            status, daten = self._post("token", {
                "grant_type": "refresh_token", "client_id": self.konfig.client_id,
                "refresh_token": refresh, "scope": " ".join(self.konfig.scopes()),
            })
            if status != 200 or not daten.get("access_token"):
                if daten.get("error") in {"invalid_grant", "interaction_required"}:
                    self._store.delete(TOKEN_SCHLUESSEL)
                    raise MicrosoftAuthFehler("nicht_angemeldet", "Die Microsoft-Sitzung ist abgelaufen oder wurde widerrufen. Bitte neu anmelden.")
                raise MicrosoftAuthFehler("antwort", _fehlertext(daten, "Das Microsoft-Token konnte nicht erneuert werden."))
            self._token_speichern(daten, alter_refresh=refresh)
            return daten["access_token"]


def _fehlertext(daten: dict[str, Any], standard: str) -> str:
    beschreibung = str(daten.get("error_description") or "").split("\r\n")[0].split("Trace ID")[0].strip()
    code = daten.get("error")
    return f"{standard} ({code}: {beschreibung[:240]})" if code else standard
