"""HTTP-Schicht für Microsoft Graph: Token, Wiederholungen, Paging, Fehler.

Kennt keine Fachlogik. Mail/Kalender/Teams bauen darauf auf.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

import requests
import urllib3

from src.infrastructure.microsoft.auth import MicrosoftAuth

log = logging.getLogger(__name__)

GRAPH_HOST = "graph.microsoft.com"
BASIS_URL = f"https://{GRAPH_HOST}/v1.0"
_WIEDERHOLBAR = {429, 502, 503, 504}
# Senden, Anlegen, Verschieben (POST/PATCH) sind nicht idempotent: nur wiederholen, wenn Microsoft die Anfrage
# nachweislich nicht ausgeführt hat (gedrosselt bzw. nicht verfügbar) – sonst droht doppelt Gesendetes (E34 Paket D).
_WIEDERHOLBAR_NICHT_IDEMPOTENT = {429, 503}
_IDEMPOTENT = {"GET", "HEAD", "OPTIONS", "PUT", "DELETE"}
_MAX_VERSUCHE = 4
_MAX_WARTEN = 30.0


class GraphFehler(RuntimeError):
    def __init__(self, status: int, code: str, nachricht: str):
        super().__init__(nachricht)
        self.status = status
        self.code = code

    @property
    def berechtigung_fehlt(self) -> bool:
        return self.status == 403 or self.code in {"Authorization_RequestDenied", "ErrorAccessDenied", "Forbidden"}

    @property
    def nicht_gefunden(self) -> bool:
        return self.status == 404


class GraphClient:
    def __init__(
        self,
        auth: MicrosoftAuth,
        *,
        session: requests.Session | None = None,
        schlafen: Callable[[float], None] = time.sleep,
        timeout: float = 60.0,
    ):
        self.auth = auth
        self._session = session or requests.Session()
        self._schlafen = schlafen
        self._timeout = timeout

    # ------------------------------------------------------------------ Kern
    def _url(self, pfad: str) -> str:
        if pfad.startswith("https://"):
            # nextLink/deltaLink: das Token darf ausschließlich an Microsoft Graph gehen.
            if urlsplit(pfad).hostname != GRAPH_HOST:
                raise GraphFehler(0, "UnsichereAdresse", "Fortsetzungs-Link zeigt nicht auf Microsoft Graph.")
            return pfad
        return f"{BASIS_URL}/{pfad.lstrip('/')}"

    def anfrage(
        self,
        methode: str,
        pfad: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        kopf: dict[str, str] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> requests.Response:
        url = self._url(pfad)
        idempotent = methode.upper() in _IDEMPOTENT
        erneuert = False
        erzwingen = False
        letzter: GraphFehler | None = None
        for versuch in range(_MAX_VERSUCHE):
            if cancel_event is not None and cancel_event.is_set():
                raise GraphFehler(0, "Abgebrochen", "Die Anfrage wurde abgebrochen.")
            token = self.auth.zugriffstoken(erzwinge_erneuerung=erzwingen)
            erzwingen = False
            kopfzeilen = {"Authorization": f"Bearer {token}", "Accept": "application/json", **(kopf or {})}
            try:
                antwort = self._session.request(methode, url, params=params, json=json, headers=kopfzeilen, timeout=self._timeout)
            except requests.RequestException as exc:
                if not idempotent and not _nicht_angekommen(exc):
                    raise GraphFehler(0, "Unklar", f"Die Verbindung zu Microsoft brach ab ({type(exc).__name__}). Ob die "
                                      "Aktion ausgeführt wurde, ist unklar – bitte erst nachsehen (z. B. in „Gesendete "
                                      "Elemente“), bevor du sie wiederholst.") from exc
                letzter = GraphFehler(0, "Netzwerk", f"Microsoft Graph ist nicht erreichbar ({type(exc).__name__}).")
                self._schlafen(min(_MAX_WARTEN, 1.5 * (2 ** versuch)))
                continue
            if antwort.status_code < 400:
                return antwort
            if antwort.status_code == 401 and not erneuert:
                erneuert = erzwingen = True   # Token wurde serverseitig ungültig: einmal erneuern
                continue
            letzter = _fehler(antwort)
            wiederholbar = _WIEDERHOLBAR if idempotent else _WIEDERHOLBAR_NICHT_IDEMPOTENT
            if antwort.status_code not in wiederholbar or versuch + 1 == _MAX_VERSUCHE:
                raise letzter
            try:
                warten = float(antwort.headers.get("Retry-After", ""))
            except ValueError:
                warten = 1.5 * (2 ** versuch)
            if warten > _MAX_WARTEN:
                raise letzter            # Oberfläche nicht minutenlang blockieren
            self._schlafen(warten)
        raise letzter or GraphFehler(0, "Unbekannt", "Microsoft Graph hat nicht geantwortet.")

    # ------------------------------------------------------------------ Komfort
    def get(self, pfad: str, params: dict[str, Any] | None = None, kopf: dict[str, str] | None = None) -> dict[str, Any]:
        return _json(self.anfrage("GET", pfad, params=params, kopf=kopf))

    def post(self, pfad: str, json: Any = None, kopf: dict[str, str] | None = None) -> dict[str, Any]:
        return _json(self.anfrage("POST", pfad, json=json, kopf=kopf))

    def patch(self, pfad: str, json: Any) -> dict[str, Any]:
        return _json(self.anfrage("PATCH", pfad, json=json))

    def delete(self, pfad: str) -> None:
        self.anfrage("DELETE", pfad)

    def get_bytes(self, pfad: str) -> bytes:
        return self.anfrage("GET", pfad, kopf={"Accept": "*/*"}).content

    def seiten(
        self,
        pfad: str,
        params: dict[str, Any] | None = None,
        *,
        kopf: dict[str, str] | None = None,
        max_eintraege: int = 200,
    ) -> Iterator[dict[str, Any]]:
        """Folgt ``@odata.nextLink`` bis ``max_eintraege`` erreicht ist."""
        geliefert = 0
        naechste: str | None = pfad
        while naechste and geliefert < max_eintraege:
            daten = self.get(naechste, params=params, kopf=kopf)
            params = None  # der nextLink enthält die Parameter bereits
            for eintrag in daten.get("value", []):
                yield eintrag
                geliefert += 1
                if geliefert >= max_eintraege:
                    return
            naechste = daten.get("@odata.nextLink")


def _nicht_angekommen(exc: requests.RequestException) -> bool:
    """True, wenn die Verbindung gar nicht zustande kam (Zeitüberschreitung beim Aufbau, Name nicht auflösbar,
    keine Verbindung) – dann hat Microsoft sicher nichts erhalten und ein neuer Versuch ist unbedenklich."""
    if isinstance(exc, requests.ConnectTimeout):
        return True
    grund = getattr(exc.args[0], "reason", None) if exc.args else None
    return isinstance(grund, urllib3.exceptions.NewConnectionError)


def _json(antwort: requests.Response) -> dict[str, Any]:
    if antwort.status_code == 204 or not antwort.content:
        return {}
    try:
        daten = antwort.json()
    except ValueError as exc:
        raise GraphFehler(antwort.status_code, "UngueltigeAntwort", "Microsoft Graph lieferte kein JSON.") from exc
    return daten if isinstance(daten, dict) else {}


def _fehler(antwort: requests.Response) -> GraphFehler:
    code, nachricht = "", ""
    try:
        fehler = antwort.json().get("error", {})
        if isinstance(fehler, dict):
            code, nachricht = str(fehler.get("code", "")), str(fehler.get("message", ""))
    except ValueError:
        pass
    status = antwort.status_code
    if status == 403:
        text = "Microsoft Graph verweigert den Zugriff: Die nötige Berechtigung wurde nicht erteilt oder ist für dieses Konto/diese Lizenz nicht verfügbar."
    elif status == 404:
        text = "Das angeforderte Element wurde bei Microsoft nicht gefunden."
    elif status == 429:
        text = "Microsoft Graph drosselt die Anfragen. Bitte später erneut versuchen."
    elif status >= 500:
        text = f"Microsoft Graph meldet einen Serverfehler (HTTP {status})."
    else:
        text = f"Microsoft Graph hat die Anfrage abgelehnt (HTTP {status})."
    if nachricht:
        text += f" [{code}: {nachricht[:200]}]"
    return GraphFehler(status, code, text)
