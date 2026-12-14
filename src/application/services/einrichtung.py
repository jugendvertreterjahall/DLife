"""Einrichtungsstatus der optionalen Verbindungen – KI, Schule, Mail (E41).

Ein Nutzer soll ohne Suchen sehen: Ist es eingerichtet? Funktioniert die Verbindung? Was geht auch ohne? Notwendig ist
für DLife nichts davon – alle drei sind optionale Erweiterungen. Hier steckt nur die Logik (prüfbar ohne Oberfläche);
die Anzeige übernimmt ``ui/einrichtung.py``.

Prüfungen laufen nur auf Wunsch (Knopf „Verbindung testen“) bzw. für die KI lokal gegen ``localhost``. Gespeichert
wird nur das Ergebnis der letzten Prüfung (Zeit, ok/offline, Meldung) – nie Zugangsdaten.
"""
from __future__ import annotations

import imaplib
import json
import socket
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from src.application.services.produkt import produkt

# Zustände
NICHT_EINGERICHTET = "nicht_eingerichtet"
EINGERICHTET = "eingerichtet"            # Zugangsdaten vorhanden, in dieser Fassung noch nicht geprüft
VERBUNDEN = "verbunden"
FEHLGESCHLAGEN = "fehlgeschlagen"
OFFLINE = "offline"
LAUFZEIT_FEHLT = "laufzeit_fehlt"
LAUFZEIT_AUS = "laufzeit_aus"
KEIN_MODELL = "kein_modell"
BEREIT = "bereit"

AMPEL = {VERBUNDEN: "ok", BEREIT: "ok", EINGERICHTET: "neutral", NICHT_EINGERICHTET: "neutral", OFFLINE: "warnung",
         KEIN_MODELL: "warnung", LAUFZEIT_AUS: "warnung", LAUFZEIT_FEHLT: "neutral", FEHLGESCHLAGEN: "fehler"}

NOTWENDIG = ("Notwendig ist nur Windows 10 oder 11 (64 Bit) und etwa 300 MB Speicherplatz. KI, Schule und Mail sind "
             "optionale Erweiterungen: DLife funktioniert vollständig ohne sie.")

WOFUER = {
    "ki": "Jarvis beantwortet freie Fragen, fasst zusammen, erklärt Lernstoff und erledigt Aufträge in natürlicher "
          "Sprache – lokal auf diesem Rechner, ohne Cloud.",
    "schule": "Lädt Noten, Stundenplan und Klassenbuch von beste.schule automatisch in DLife.",
    "mail": "Postfach lesen und schreiben, Mails zu Aufgaben oder Terminen machen und Jarvis Aufträge per Mail geben.",
}
OHNE = {
    "ki": "Ohne KI funktionieren alle Bereiche: Aufgaben, Notizen, Kalender, Lernpläne, Noten, Fitness, Passwörter "
          "und Backups. Feste Jarvis-Aufträge wie „Lege ein ToDo … an“ gehen ebenfalls.",
    "schule": "Ohne Verbindung: Noten selbst eintragen (Notenverlauf), Schulziele, Lernpläne und Schulprojekte. "
              "Bereits geladene Noten bleiben sichtbar.",
    "mail": "Ohne Mailkonto funktioniert alles außer dem Postfach und den Mail-Aufträgen an Jarvis.",
}
TITEL = {"ki": "KI (Jarvis)", "schule": "Schule (beste.schule)", "mail": "E-Mail"}


@dataclass(frozen=True, slots=True)
class Pruefung:
    ok: bool
    offline: bool
    meldung: str
    zeit: str = ""

    @classmethod
    def jetzt(cls, ok: bool, offline: bool, meldung: str) -> Pruefung:
        return cls(ok, offline, meldung, datetime.now().replace(microsecond=0).isoformat())

    def zeit_text(self) -> str:
        try:
            return datetime.fromisoformat(self.zeit).strftime("%d.%m. %H:%M")
        except ValueError:
            return ""


@dataclass(frozen=True, slots=True)
class BereichStatus:
    bereich: str
    zustand: str
    kurz: str
    erklaerung: str
    optional: bool = True

    @property
    def titel(self) -> str:
        return TITEL[self.bereich]

    @property
    def ampel(self) -> str:
        return AMPEL.get(self.zustand, "neutral")

    @property
    def wofuer(self) -> str:
        return WOFUER[self.bereich]

    @property
    def ohne_verbindung(self) -> str:
        return OHNE[self.bereich]


def _mit_support(text: str) -> str:
    return f"{text} {produkt().support_text()}"


# --------------------------------------------------------------------------- Status berechnen
def ki_status(laufzeit: Any | None) -> BereichStatus:
    """``laufzeit``: ``LaufzeitStatus`` aus ``ollama_einrichtung`` (None = noch nicht geprüft)."""
    if laufzeit is None:
        return BereichStatus("ki", EINGERICHTET, "Wird geprüft …", "DLife fragt die lokale KI-Laufzeit ab.")
    if laufzeit.laeuft and laufzeit.modelle:
        return BereichStatus("ki", BEREIT, f"Bereit – Ollama {laufzeit.version}, {len(laufzeit.modelle)} Modell(e)",
                             "Jarvis kann lokale Modelle verwenden. Weitere Modelle findest du unter „KI einrichten“.")
    if laufzeit.laeuft:
        return BereichStatus("ki", KEIN_MODELL, "Ollama läuft, aber es ist noch kein Modell installiert",
                             "Wähle unter „KI einrichten“ ein Modell, das zu deinem Rechner passt – DLife zeigt Größe, "
                             "Speicherbedarf und Lizenz, bevor etwas geladen wird.")
    if laufzeit.installiert:
        return BereichStatus("ki", LAUFZEIT_AUS, "Ollama ist installiert, läuft aber nicht",
                             "Starte Ollama mit „KI einrichten“ → „Ollama starten“ (oder über das Windows-Startmenü).")
    return BereichStatus("ki", LAUFZEIT_FEHLT, "Nicht eingerichtet – die KI-Laufzeit Ollama fehlt",
                         "Für lokale KI braucht DLife das kostenlose Programm Ollama. „KI einrichten“ erklärt die "
                         "Schritte und öffnet auf Wunsch die offizielle Downloadseite.")


def schule_status(token_vorhanden: bool, pruefung: Pruefung | None) -> BereichStatus:
    if not token_vorhanden:
        return BereichStatus("schule", NICHT_EINGERICHTET, "Nicht verbunden",
                             "Verbinde dein beste.schule-Konto mit einem persönlichen Zugangsschlüssel (Token) – "
                             "„Schule einrichten“ führt dich durch die Schritte.")
    if pruefung is None:
        return BereichStatus("schule", EINGERICHTET, "Verbunden (noch nicht geprüft)",
                             "Mit „Verbindung testen“ prüft DLife, ob beste.schule den Zugang annimmt.")
    if pruefung.ok:
        return BereichStatus("schule", VERBUNDEN, f"Verbunden – zuletzt geprüft {pruefung.zeit_text()}", pruefung.meldung)
    if pruefung.offline:
        return BereichStatus("schule", OFFLINE, "Offline – beste.schule ist gerade nicht erreichbar",
                             f"{pruefung.meldung} Deine gespeicherten Noten bleiben nutzbar; später erneut testen.")
    return BereichStatus("schule", FEHLGESCHLAGEN, "Verbindung fehlgeschlagen", _mit_support(pruefung.meldung))


def mail_status(config: Any, pruefung: Pruefung | None) -> BereichStatus:
    if not getattr(config, "ist_konfiguriert", False):
        return BereichStatus("mail", NICHT_EINGERICHTET, "Kein Mailkonto eingerichtet",
                             "Trage unter „Mail einrichten“ Adresse, Passwort (bzw. Anwendungspasswort) und "
                             "IMAP-Server ein. Das Passwort wird geschützt gespeichert.")
    adresse = getattr(config, "adresse", "")
    if pruefung is None:
        return BereichStatus("mail", EINGERICHTET, f"Eingerichtet: {adresse} (noch nicht geprüft)",
                             "Mit „Verbindung testen“ meldet sich DLife einmal an und wieder ab – ohne Mails zu lesen.")
    if pruefung.ok:
        return BereichStatus("mail", VERBUNDEN, f"Verbunden: {adresse} – geprüft {pruefung.zeit_text()}", pruefung.meldung)
    if pruefung.offline:
        return BereichStatus("mail", OFFLINE, "Offline – Mailserver nicht erreichbar",
                             f"{pruefung.meldung} Später erneut testen.")
    return BereichStatus("mail", FEHLGESCHLAGEN, "Anmeldung fehlgeschlagen", _mit_support(pruefung.meldung))


# --------------------------------------------------------------------------- Prüfen (nur auf Wunsch)
def schule_testen(token: str, api_klasse: Any = None) -> Pruefung:
    if api_klasse is None:
        from Dashboards.BesteSchule.api_client import BesteSchuleAPI as api_klasse
    import requests

    from Dashboards.BesteSchule.api_client import BesteSchuleAPIError

    try:
        api_klasse(token).verbindung_testen()
    except ValueError as exc:
        return Pruefung.jetzt(False, False, str(exc))
    except BesteSchuleAPIError as exc:
        offline = isinstance(exc.__cause__, (requests.exceptions.ConnectionError, requests.exceptions.Timeout))
        if getattr(exc, "status_code", None) == 401:
            return Pruefung.jetzt(False, False, "beste.schule hat den Zugangsschlüssel abgelehnt. Lösung: auf "
                                                "beste.schule einen neuen Token erzeugen und neu verbinden.")
        return Pruefung.jetzt(False, offline, str(exc))
    return Pruefung.jetzt(True, False, "beste.schule hat den Zugang bestätigt.")


def mail_testen(config: Any, client_klasse: Any = None) -> Pruefung:
    if client_klasse is None:
        from mail.client import ImapMailClient as client_klasse
    host = getattr(config, "imap_host", "")
    try:
        client_klasse(config).verbindung_testen()
    except imaplib.IMAP4.error:
        return Pruefung.jetzt(False, False, "Der Server hat die Anmeldung abgelehnt. Lösung: Adresse und Passwort "
                                            "prüfen; bei web.de/GMX den IMAP-Zugriff erlauben; mit Zwei-Faktor-"
                                            "Anmeldung ein Anwendungspasswort verwenden.")
    except socket.gaierror:
        return Pruefung.jetzt(False, True, f"Der Server „{host}“ wurde nicht gefunden – Tippfehler im Servernamen "
                                           "oder keine Internetverbindung.")
    except (TimeoutError, ConnectionError) as exc:
        return Pruefung.jetzt(False, True, f"„{host}“ antwortet nicht ({type(exc).__name__}). Internetverbindung "
                                           "und Port prüfen.")
    except OSError as exc:
        return Pruefung.jetzt(False, True, f"Verbindung zu „{host}“ fehlgeschlagen ({type(exc).__name__}).")
    except Exception as exc:  # noqa: BLE001 – z. B. MailClientFehler
        return Pruefung.jetzt(False, False, str(exc) or type(exc).__name__)
    return Pruefung.jetzt(True, False, "Anmeldung erfolgreich (es wurde keine Mail gelesen).")


# --------------------------------------------------------------------------- letzte Prüfungen merken
class PruefungsSpeicher:
    """Letzte Prüfung je Bereich in ``<Daten>/Einstellungen/einrichtung_pruefungen.json`` – ohne Zugangsdaten."""

    def __init__(self, datenordner: Path):
        self.datei = Path(datenordner) / "Einstellungen" / "einrichtung_pruefungen.json"

    def _alle(self) -> dict[str, dict]:
        try:
            daten = json.loads(self.datei.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return daten if isinstance(daten, dict) else {}

    def holen(self, bereich: str) -> Pruefung | None:
        roh = self._alle().get(bereich)
        try:
            return Pruefung(bool(roh["ok"]), bool(roh["offline"]), str(roh["meldung"]), str(roh.get("zeit", "")))
        except (TypeError, KeyError):
            return None

    def merken(self, bereich: str, pruefung: Pruefung | None) -> None:
        alle = self._alle()
        if pruefung is None:
            alle.pop(bereich, None)
        else:
            alle[bereich] = asdict(pruefung)
        self.datei.parent.mkdir(parents=True, exist_ok=True)
        from src.infrastructure.security.secret_store import atomar_schreiben
        atomar_schreiben(self.datei, json.dumps(alle, ensure_ascii=False, indent=1))
