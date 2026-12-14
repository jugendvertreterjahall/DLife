"""IMAP-Client für den Mail-Abruf. Aktuell auf Web.de zugeschnitten
(imap.web.de:993, SSL), Host/Port sind aber konfigurierbar. Reine
Netzwerk-/Parsing-Schicht - kennt weder Commands noch DLive.

Web.de-Hinweis (Stand September 2026): IMAP muss in den Web.de-
Kontoeinstellungen aktiviert sein, und bei aktivierter Zwei-Faktor-
Authentifizierung wird ein Anwendungspasswort statt des normalen Passworts
benötigt (siehe README_MAIL.md, Abschnitt "Einrichtung")."""
from __future__ import annotations

import email
import hashlib
import imaplib
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime
from typing import List, Optional

from .config import MailConfig
from .models import RawEmail


class MailClientFehler(Exception):
    """IMAP-Verbindungs- oder Abruffehler."""


def _dekodiere(text: Optional[str]) -> str:
    if not text:
        return ""
    try:
        return str(make_header(decode_header(text)))
    except Exception:
        return text


def _extrahiere_body(nachricht: "email.message.Message") -> str:
    if nachricht.is_multipart():
        for teil in nachricht.walk():
            if teil.get_content_type() == "text/plain" and not teil.get(
                "Content-Disposition"
            ):
                payload = teil.get_payload(decode=True)
                if payload is not None:
                    zeichensatz = teil.get_content_charset() or "utf-8"
                    return payload.decode(zeichensatz, errors="replace")
        return ""
    payload = nachricht.get_payload(decode=True)
    if payload is None:
        return ""
    zeichensatz = nachricht.get_content_charset() or "utf-8"
    return payload.decode(zeichensatz, errors="replace")


def zu_raw_email(nachricht: "email.message.Message") -> RawEmail:
    """Öffentlich (kein '_'-Präfix), damit dies ohne echte IMAP-Verbindung
    getestet werden kann (siehe tests/test_client.py)."""
    _, absender = parseaddr(nachricht.get("From", ""))
    betreff = _dekodiere(nachricht.get("Subject", ""))
    body = _extrahiere_body(nachricht)

    datum = None
    datum_header = nachricht.get("Date")
    if datum_header:
        try:
            datum = parsedate_to_datetime(datum_header)
        except (TypeError, ValueError):
            datum = None

    message_id = (nachricht.get("Message-ID") or "").strip()
    if not message_id:
        # Fallback für Mails ohne Message-ID-Header (selten, aber laut
        # Spezifikation Abschnitt 11 muss auch das dedupliziert werden).
        basis = f"{absender}|{betreff}|{datum_header or ''}|{body[:200]}"
        message_id = "sha256:" + hashlib.sha256(
            basis.encode("utf-8", errors="ignore")
        ).hexdigest()

    return RawEmail(
        message_id=message_id,
        absender=absender,
        betreff=betreff,
        body=body,
        datum=datum,
    )


class ImapMailClient:
    """Dünner Wrapper um imaplib für das DLive-Mail-Modul."""

    def __init__(self, config: MailConfig):
        self._config = config

    def verbindung_testen(self, timeout: float = 15.0) -> None:
        """E41: Nur anmelden und wieder abmelden – liest keine Mail. Wirft ``imaplib.IMAP4.error`` (Anmeldung
        abgelehnt) oder ``OSError`` (Server nicht erreichbar/unbekannt) unverändert, damit der Aufrufer sie
        verständlich einordnen kann."""
        if not self._config.ist_konfiguriert:
            raise MailClientFehler("Mail-Zugangsdaten fehlen.")
        with imaplib.IMAP4_SSL(self._config.imap_host, self._config.imap_port, timeout=timeout) as verbindung:
            verbindung.login(self._config.adresse, self._config.passwort)
            verbindung.logout()

    def hole_letzte_mails(self, anzahl: Optional[int] = None) -> List[RawEmail]:
        """Holt die letzten 'anzahl' Mails aus dem Posteingang (neueste
        zuerst). Nutzt BODY.PEEK[], damit der Gelesen-Status im Postfach
        NICHT verändert wird - Duplikat-Schutz läuft komplett über
        processor/storage.py, unabhängig von IMAP-Flags."""
        if not self._config.ist_konfiguriert:
            raise MailClientFehler(
                "Mail-Zugangsdaten fehlen. Bitte DLIVE_MAIL_ADDRESS und "
                "DLIVE_MAIL_PASSWORD in der .env setzen (siehe .env.example)."
            )

        anzahl = anzahl or self._config.abrufanzahl
        try:
            with imaplib.IMAP4_SSL(
                self._config.imap_host, self._config.imap_port
            ) as verbindung:
                verbindung.login(self._config.adresse, self._config.passwort)
                verbindung.select("INBOX", readonly=True)

                status, daten = verbindung.search(None, "ALL")
                if status != "OK":
                    raise MailClientFehler(f"IMAP SEARCH fehlgeschlagen: {status}")

                alle_ids = daten[0].split()
                letzte_ids = alle_ids[-anzahl:] if anzahl else alle_ids

                mails: List[RawEmail] = []
                for msg_id in reversed(letzte_ids):
                    status, msg_daten = verbindung.fetch(msg_id, "(BODY.PEEK[])")
                    if status != "OK" or not msg_daten or msg_daten[0] is None:
                        continue
                    rohnachricht = msg_daten[0][1]
                    nachricht = email.message_from_bytes(rohnachricht)
                    mails.append(zu_raw_email(nachricht))
                return mails
        except imaplib.IMAP4.error as exc:
            raise MailClientFehler(
                f"IMAP-Anmeldung/Abruf fehlgeschlagen: {exc}"
            ) from exc
        except OSError as exc:
            raise MailClientFehler(
                f"Verbindung zu {self._config.imap_host}:{self._config.imap_port} "
                f"fehlgeschlagen: {exc}"
            ) from exc
