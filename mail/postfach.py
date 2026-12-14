"""Postfach: Mail-Client für das eigene IMAP-/SMTP-Konto (Arbeitsauftrag E34, Paket D, 11.12.2026).

Vorher konnte DLive vom eigenen Konto (z. B. web.de) nur die letzten Nachrichten des Posteingangs lesen, um
„[DLive]“-Befehlsmails zu verarbeiten – kein Ordner, kein Lesen mit Anhängen, kein Antworten. Dieses Modul (ohne GUI,
Verbindungen austauschbar für Tests) bietet:

* Ordner mit deutschen Namen (Rollen aus den IMAP-Kennzeichen \\Sent, \\Trash … bzw. üblichen Namen),
* Nachrichtenliste (Kopfzeilen, gelesen/markiert, Größe) ohne den Gelesen-Status zu verändern – Ordner und Liste in
  einer einzigen Verbindung,
* Nachricht lesen (Text, sonst HTML als reiner Text – externe Bilder und Zählpixel werden nie geladen) mit Anhängen;
  Anhang speichern (nie über eine vorhandene Datei),
* gelesen/ungelesen, markieren, archivieren (der Ordner „Archiv“ wird auf Wunsch angelegt), löschen (in den
  Papierkorb; im Papierkorb endgültig – die Oberfläche fragt vorher),
* Senden, Antworten (auch an alle) und Weiterleiten per SMTP mit Cc und Bcc (Bcc-Empfänger stehen nicht in der
  versendeten Nachricht); Kopie in „Gesendet“ (außer bei Gmail, das sie selbst ablegt). Gesendet wird nur, wenn die
  Oberfläche es nach Bestätigung des Nutzers aufruft.

DLive speichert dabei keine Nachrichten lokal. Fehlermeldungen sind deutsch und enthalten nie Zugangsdaten.
"""
from __future__ import annotations

import base64
import contextlib
import copy
import email
import email.errors
import email.policy
import html
import imaplib
import mimetypes
import re
import smtplib
import ssl
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import (
    formatdate,
    getaddresses,
    make_msgid,
    parseaddr,
    parsedate_to_datetime,
)
from pathlib import Path
from typing import Any

from .config import MailConfig

ROLLEN_NAMEN = {"inbox": "Posteingang", "drafts": "Entwürfe", "sent": "Gesendet", "archive": "Archiv",
                "junk": "Spam", "trash": "Papierkorb"}
_ROLLEN_REIHENFOLGE = ("inbox", "drafts", "sent", "archive", "junk", "trash")
_ROLLEN_KENNZEICHEN = {"\\sent": "sent", "\\drafts": "drafts", "\\trash": "trash", "\\junk": "junk",
                       "\\archive": "archive"}
_ROLLEN_ORDNERNAMEN = {
    "sent": ("gesendet", "gesendete objekte", "gesendete elemente", "sent", "sent items", "sent messages", "sent mail"),
    "drafts": ("entwürfe", "entwurf", "drafts"),
    "trash": ("papierkorb", "gelöscht", "gelöschte objekte", "gelöschte elemente", "trash", "deleted items",
              "deleted messages", "bin"),
    "junk": ("spam", "junk", "unerwünscht", "junk-e-mail", "junk e-mail", "spamverdacht"),
    "archive": ("archiv", "archive"),
}
# Bekannte Anbieter: IMAP-Server → (SMTP-Server, Port). Sonst „imap.“ → „smtp.“, Port 587 (STARTTLS).
_SMTP_BEKANNT = {
    "imap.web.de": ("smtp.web.de", 587), "imap.gmx.net": ("mail.gmx.net", 587), "imap.gmx.com": ("mail.gmx.com", 587),
    "imap.gmail.com": ("smtp.gmail.com", 465), "outlook.office365.com": ("smtp.office365.com", 587),
    "imap-mail.outlook.com": ("smtp-mail.outlook.com", 587), "imap.ionos.de": ("smtp.ionos.de", 465),
    "imap.mail.me.com": ("smtp.mail.me.com", 587), "secureimap.t-online.de": ("securesmtp.t-online.de", 465),
    "imap.mail.yahoo.com": ("smtp.mail.yahoo.com", 465), "imap.posteo.de": ("posteo.de", 587),
    "imap.mailbox.org": ("smtp.mailbox.org", 465),
}
ARCHIV_NAME = "Archiv"
_KOPF_ABRUF = "(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE CONTENT-TYPE)])"
# E37 F5: Aufträge per Mail – erst nur Betreffe (PEEK), Inhalt nur bei passendem Präfix. Antworten von DLive tragen
# ANTWORT_KENNUNG und gelten nie als Auftrag (Schleifenschutz).
_BEFEHL_KOEPFE = "(UID BODY.PEEK[HEADER.FIELDS (SUBJECT)])"
ANTWORT_KENNUNG = "X-DLive-Antwort"
_MONATE_IMAP = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_LIST_ZEILE = re.compile(r'^\((?P<kennzeichen>[^)]*)\)\s+(?P<trenner>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.+)$')
_MAX_LISTE = 200
_WINDOWS_RESERVIERT = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_LESEFEHLER = (email.errors.MessageError, ValueError, IndexError, TypeError, AttributeError, LookupError)


class PostfachFehler(Exception):
    """Verständliche Fehlermeldung für die Oberfläche (ohne Zugangsdaten)."""


@dataclass(frozen=True)
class Ordner:
    name: str                       # Name auf dem Server (IMAP-UTF-7), so wird er angesprochen
    anzeige: str                    # für Menschen
    rolle: str = ""                 # inbox | drafts | sent | archive | junk | trash | ""


@dataclass(frozen=True)
class Kopf:
    uid: str
    ordner: str
    betreff: str
    absender_name: str
    absender_adresse: str
    an: str
    datum: datetime | None
    gelesen: bool
    markiert: bool = False
    groesse: int = 0
    anhang_vermutet: bool = False   # multipart/mixed – genau weiß man es erst beim Öffnen

    @property
    def absender(self) -> str:
        return adresse_text(self.absender_name, self.absender_adresse)

    @property
    def absender_kurz(self) -> str:
        return self.absender_name or self.absender_adresse or "(unbekannt)"


@dataclass(frozen=True)
class Anhang:
    index: int
    name: str
    typ: str
    groesse: int


@dataclass
class Nachricht:
    kopf: Kopf
    text: str
    anhaenge: list[Anhang] = field(default_factory=list)
    cc: str = ""
    antwort_an: str = ""
    nachrichten_id: str = ""
    referenzen: str = ""


@dataclass
class Entwurf:
    an: str
    betreff: str
    text: str
    cc: str = ""
    bcc: str = ""
    anhaenge: list[Path] = field(default_factory=list)
    antwort_auf_id: str = ""
    referenzen: str = ""
    weiterleiten_von: tuple[str, str] | None = None      # (Ordner, UID) – deren Anhänge kommen mit
    kopfzeilen: dict[str, str] = field(default_factory=dict)   # zusätzliche Kopfzeilen (z. B. ANTWORT_KENNUNG)


@dataclass(frozen=True)
class BefehlsMail:
    """Eine „[DLive]“-Nachricht im Posteingang (E37 F5) – nur gelesen, nichts auf dem Server verändert."""
    uid: str
    nachrichten_id: str
    absender: str                    # nur die Adresse, klein geschrieben
    betreff: str
    text: str
    datum: datetime | None
    pruefung: str = ""               # oberste „Authentication-Results“-Zeile (vom empfangenden Server)
    eigene_antwort: bool = False     # von DLive selbst gesendet (ANTWORT_KENNUNG)


@dataclass(frozen=True)
class Abruf:
    ordner: list[Ordner]
    koepfe: list[Kopf]
    gesamt: int                     # Nachrichten im Ordner insgesamt (geladen sind die neuesten)


# ------------------------------------------------------------------ Hilfen
def utf7_dekodieren(name: str) -> str:
    """IMAP-Ordnernamen (modifiziertes UTF-7, RFC 3501) lesbar machen: „Entw&APw-rfe“ → „Entwürfe“."""
    def ersetzen(treffer: re.Match[str]) -> str:
        teil = treffer.group(1)
        if not teil:
            return "&"
        roh = teil.replace(",", "/")
        roh += "=" * (-len(roh) % 4)
        try:
            return base64.b64decode(roh).decode("utf-16-be")
        except (ValueError, UnicodeDecodeError):
            return treffer.group(0)
    return re.sub(r"&([^-]*)-", ersetzen, name)


def _quote(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _text(wert: Any) -> str:
    return " ".join(str(wert or "").split())


def adresse_text(name: str, adresse: str) -> str:
    """„Name <adresse>“ – Namen mit Sonderzeichen (Komma …) in Anführungszeichen, damit sie wieder lesbar sind."""
    if not name:
        return adresse
    if re.search(r'[,;<>()"@\[\]:\\]', name):
        name = '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return f"{name} <{adresse}>" if adresse else name


def html_zu_text(inhalt: str) -> str:
    inhalt = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", inhalt)
    inhalt = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>|</h[1-6]>", "\n", inhalt)
    inhalt = re.sub(r"(?s)<[^>]+>", "", inhalt)
    zeilen = [" ".join(z.split()) for z in html.unescape(inhalt).splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(zeilen)).strip()


def smtp_server(config: MailConfig) -> tuple[str, int]:
    host = (getattr(config, "smtp_host", "") or "").strip()
    if host:
        return host, int(getattr(config, "smtp_port", 0) or 587)
    imap = config.imap_host.strip().casefold()
    if imap in _SMTP_BEKANNT:
        return _SMTP_BEKANNT[imap]
    return (("smtp." + imap[5:]) if imap.startswith("imap.") else imap), 587


def _adressen(feld: str) -> list[tuple[str, str]]:
    if "\n" in feld or "\r" in feld:
        raise PostfachFehler("Empfängerfelder dürfen keine Zeilenumbrüche enthalten.")
    paare = [(n, a) for n, a in getaddresses([feld.replace(";", ",")]) if a]
    for _name, adresse in paare:
        if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", adresse):
            raise PostfachFehler(f"„{adresse}“ ist keine gültige E-Mail-Adresse.")
    return paare


def betreff_mit(praefix: str, betreff: str) -> str:
    """„Re: Re: AW: Hallo“ → „Re: Hallo“ (keine Ketten aus Präfixen)."""
    rest = re.sub(r"^(?:\s*(?:re|aw|wg|fw|fwd)\s*:\s*)+", "", betreff or "", flags=re.IGNORECASE).strip()
    return f"{praefix}: {rest}" if rest else f"{praefix}:"


def _fetch_teile(daten: list | None) -> Iterator[tuple[str, bytes]]:
    """(Metadaten, Literal) je Nachricht einer FETCH-Antwort. Die Metadaten schließen ein, was nach dem Literal
    folgt – manche Server senden FLAGS erst dort."""
    daten = daten or []
    for i, teil in enumerate(daten):
        if not isinstance(teil, tuple) or len(teil) < 2:
            continue
        danach = daten[i + 1] if i + 1 < len(daten) and isinstance(daten[i + 1], bytes) else b""
        kopf = teil[0] if isinstance(teil[0], bytes) else str(teil[0]).encode()
        yield (kopf + b" " + danach).decode("utf-8", "replace"), teil[1] or b""


def _kennzeichen(meta: str) -> str:
    treffer = re.search(r"\bFLAGS \(([^)]*)\)", meta)
    return treffer.group(1).casefold() if treffer else ""


def _koerper(mail: Any) -> Any:
    try:
        return mail.get_body(preferencelist=("plain", "html"))
    except _LESEFEHLER:
        return None


def _koerper_text(mail: Any) -> str:
    koerper = _koerper(mail)
    if koerper is None:
        return ""
    try:
        inhalt = koerper.get_content()
    except _LESEFEHLER:
        inhalt = (koerper.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if not isinstance(inhalt, str):
        return ""
    inhalt = inhalt.replace("\r\n", "\n").replace("\r", "\n")
    return html_zu_text(inhalt) if koerper.get_content_subtype() == "html" else inhalt.strip()


def _anhang_teile(mail: Any) -> list[Any]:
    """Alle Anhänge (auch in verschachtelten Teilen, z. B. signierten Mails); eine angehängte Nachricht zählt als
    ein Anhang. Der angezeigte Text und eingebettete Bilder zählen nicht."""
    koerper, teile = _koerper(mail), []

    def besuchen(teil: Any) -> None:
        typ = teil.get_content_type()
        if typ == "message/rfc822" and teil is not mail:
            teile.append(teil)
            return
        if teil.is_multipart():
            for unter in teil.iter_parts():
                besuchen(unter)
            return
        if teil is koerper:
            return
        try:
            art, name = teil.get_content_disposition(), teil.get_filename()
        except _LESEFEHLER:
            art, name = "attachment", None
        if art == "attachment" or (name and art != "inline") or (
                art is None and not typ.startswith("text/") and teil.get("Content-ID") is None):
            teile.append(teil)

    with contextlib.suppress(*_LESEFEHLER):
        besuchen(mail)
    return teile


def _anhang_bytes(teil: Any) -> bytes:
    try:
        if teil.get_content_type() == "message/rfc822":
            return teil.get_payload(0).as_bytes()
        return teil.get_payload(decode=True) or b""
    except _LESEFEHLER:
        return b""


def _anhang_name(teil: Any, index: int) -> str:
    try:
        name = teil.get_filename()
        if not name and teil.get_content_type() == "message/rfc822":
            betreff = _text(teil.get_payload(0).get("Subject", ""))
            name = f"{betreff or 'Weitergeleitete Nachricht'}.eml"
    except _LESEFEHLER:
        name = None
    return name or f"Anhang {index + 1}"


def sicherer_dateiname(name: str) -> str:
    """Nur der Dateiname, ohne Pfadteile und unter Windows verbotene Zeichen/Namen."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]          # kein Path(): „A:…“ wäre unter Windows ein Laufwerk
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .") or "Anhang"
    if name.split(".")[0].upper() in _WINDOWS_RESERVIERT:
        name = "_" + name
    if len(name) > 150:
        endung = Path(name).suffix[:12]
        name = name[: 150 - len(endung)] + endung
    return name


# ------------------------------------------------------------------ Postfach
class Postfach:
    def __init__(self, config: MailConfig, *, imap_verbinder: Callable[[], Any] | None = None,
                 smtp_verbinder: Callable[[], Any] | None = None):
        self.config = config
        self._imap_verbinder = imap_verbinder or self._imap_standard
        self._smtp_verbinder = smtp_verbinder or self._smtp_standard
        self._ordner_cache: list[Ordner] | None = None
        self._trenner = "/"

    # -- Verbindungen
    def _imap_standard(self) -> Any:
        verbindung = imaplib.IMAP4_SSL(self.config.imap_host, self.config.imap_port,
                                       ssl_context=ssl.create_default_context(), timeout=30)
        verbindung.login(self.config.adresse, self.config.passwort)
        with contextlib.suppress(imaplib.IMAP4.error, OSError):      # nach der Anmeldung nennen Server oft mehr (MOVE …)
            status, daten = verbindung.capability()
            if status == "OK" and daten and daten[-1]:
                verbindung.capabilities = tuple(daten[-1].decode("ascii", "replace").upper().split())
        return verbindung

    def _smtp_standard(self) -> Any:
        host, port = smtp_server(self.config)
        kontext = ssl.create_default_context()
        if port == 465:
            verbindung = smtplib.SMTP_SSL(host, port, context=kontext, timeout=30)
        else:
            verbindung = smtplib.SMTP(host, port, timeout=30)
            verbindung.starttls(context=kontext)
        verbindung.login(self.config.adresse, self.config.passwort)
        return verbindung

    def _anmelde_hinweis(self) -> str:
        host = self.config.imap_host.casefold()
        if "web.de" in host or "gmx" in host:
            return " Bei web.de/GMX muss außerdem in den Web-Einstellungen der „POP3/IMAP-Abruf“ erlaubt sein."
        if "gmail" in host:
            return " Gmail verlangt ein App-Passwort (Google-Konto → Sicherheit)."
        return ""

    @contextlib.contextmanager
    def _imap(self) -> Iterator[Any]:
        if not self.config.ist_konfiguriert:
            raise PostfachFehler("Kein Mailkonto eingerichtet – bitte zuerst „Konto …“ öffnen und Adresse und "
                                 "Passwort hinterlegen.")
        try:
            verbindung = self._imap_verbinder()
        except imaplib.IMAP4.error as exc:
            raise PostfachFehler("Anmeldung beim Mailserver abgelehnt – bitte Adresse und (App-)Passwort prüfen."
                                 + self._anmelde_hinweis()) from exc
        except OSError as exc:
            raise PostfachFehler(f"Keine Verbindung zu {self.config.imap_host} – Internetverbindung oder "
                                 f"Serveradresse prüfen.") from exc
        try:
            yield verbindung
        except imaplib.IMAP4.abort as exc:
            raise PostfachFehler("Die Verbindung zum Mailserver ist abgebrochen – bitte erneut versuchen.") from exc
        except imaplib.IMAP4.error as exc:
            raise PostfachFehler(f"Der Mailserver hat die Aktion abgelehnt ({_text(exc)[:120]}).") from exc
        except OSError as exc:
            raise PostfachFehler("Die Verbindung zum Mailserver ist abgebrochen – bitte erneut versuchen.") from exc
        finally:
            with contextlib.suppress(Exception):
                verbindung.logout()

    @staticmethod
    def _ok(antwort: tuple[str, Any], was: str) -> Any:
        status, daten = antwort
        if status != "OK":
            raise PostfachFehler(f"{was} fehlgeschlagen ({_text(daten)[:120]}).")
        return daten

    def _auswaehlen(self, verbindung: Any, ordner: str, *, nur_lesen: bool) -> None:
        self._ok(verbindung.select(_quote(ordner), readonly=nur_lesen), f"Öffnen von „{utf7_dekodieren(ordner)}“")

    @staticmethod
    def _faehig(verbindung: Any, faehigkeit: str) -> bool:
        return faehigkeit in {str(c).upper() for c in getattr(verbindung, "capabilities", ())}

    # -- Ordner
    def _ordner_laden(self, verbindung: Any) -> list[Ordner]:
        roh = []                    # (Name, Pfadteile, Rolle, Rang: 0 = Server-Kennzeichen, 1 = üblicher Name)
        for zeile in self._ok(verbindung.list(), "Ordnerliste") or []:
            if isinstance(zeile, tuple):
                zeile = b" ".join(t for t in zeile if isinstance(t, bytes))
            text = zeile.decode("utf-8", "replace") if isinstance(zeile, bytes) else str(zeile)
            treffer = _LIST_ZEILE.match(text.strip())
            if not treffer:
                continue
            kennzeichen = treffer.group("kennzeichen").casefold().split()
            if "\\noselect" in kennzeichen or "\\nonexistent" in kennzeichen:
                continue
            name = treffer.group("name").strip()
            if name.startswith('"') and name.endswith('"'):
                name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            trenner = treffer.group("trenner")
            trenner = "" if trenner == "NIL" else trenner[1:-1].replace("\\\\", "\\")
            if trenner:
                self._trenner = trenner
            teile = utf7_dekodieren(name).split(trenner) if trenner else [utf7_dekodieren(name)]
            rolle, rang = ("inbox", 0) if name.upper() == "INBOX" else (
                next((r for k, r in _ROLLEN_KENNZEICHEN.items() if k in kennzeichen), ""), 0)
            if not rolle and (len(teile) == 1 or (len(teile) == 2 and teile[0].upper() == "INBOX")):
                rolle, rang = next((r for r, namen in _ROLLEN_ORDNERNAMEN.items() if teile[-1].casefold() in namen), ""), 1
            roh.append((name, teile, rolle, rang))
        beste: dict[str, tuple[int, int]] = {}
        for nummer, (_name, _teile, rolle, rang) in enumerate(roh):
            if rolle and (rolle not in beste or rang < beste[rolle][0]):
                beste[rolle] = (rang, nummer)
        ergebnis = []
        for nummer, (name, teile, rolle, _rang) in enumerate(roh):
            if rolle and beste[rolle][1] != nummer:
                rolle = ""                                  # je Rolle zählt nur ein Ordner
            if teile[0].upper() == "INBOX":
                teile = ["Posteingang", *teile[1:]]
            ergebnis.append(Ordner(name=name, anzeige=ROLLEN_NAMEN[rolle] if rolle else " › ".join(teile), rolle=rolle))
        ergebnis.sort(key=lambda o: (_ROLLEN_REIHENFOLGE.index(o.rolle) if o.rolle else 99, o.anzeige.casefold()))
        self._ordner_cache = ergebnis
        return ergebnis

    def ordner(self, *, neu_laden: bool = False) -> list[Ordner]:
        if self._ordner_cache is not None and not neu_laden:
            return self._ordner_cache
        with self._imap() as verbindung:
            return self._ordner_laden(verbindung)

    @property
    def bekannte_ordner(self) -> list[Ordner]:
        """Zuletzt abgerufene Ordnerliste – ohne Netzwerk; leer, solange nichts abgerufen wurde."""
        return list(self._ordner_cache or [])

    def ordner_mit_rolle(self, rolle: str) -> Ordner | None:
        return next((o for o in self.ordner() if o.rolle == rolle), None)

    def archiv_anlegen(self) -> Ordner:
        """Legt den Ordner „Archiv“ an (falls nötig unterhalb von INBOX, wie manche Server es verlangen)."""
        vorhanden = self.ordner_mit_rolle("archive")
        if vorhanden is not None:
            return vorhanden
        namen = [o.name for o in self.ordner() if o.name.upper() != "INBOX"]
        praefix = f"INBOX{self._trenner}"
        name = praefix + ARCHIV_NAME if namen and all(n.upper().startswith(praefix.upper()) for n in namen) else ARCHIV_NAME
        with self._imap() as verbindung:
            self._ok(verbindung.create(_quote(name)), f"Anlegen des Ordners „{ARCHIV_NAME}“")
            with contextlib.suppress(Exception):
                verbindung.subscribe(_quote(name))
            self._ordner_laden(verbindung)
        archiv = self.ordner_mit_rolle("archive")
        if archiv is None:
            raise PostfachFehler(f"Der Ordner „{ARCHIV_NAME}“ wurde angelegt, ist aber noch nicht sichtbar – bitte "
                                 f"„Abrufen“ und erneut versuchen.")
        return archiv

    # -- Lesen
    def abrufen(self, ordner: str = "INBOX", anzahl: int = 50) -> Abruf:
        """Ordnerliste und die neuesten ``anzahl`` Nachrichten von ``ordner`` – eine Verbindung, nur lesend."""
        with self._imap() as verbindung:
            ordner_liste = self._ordner_laden(verbindung)
            koepfe, gesamt = self._koepfe_laden(verbindung, ordner, anzahl)
        return Abruf(ordner_liste, koepfe, gesamt)

    def befehle_abrufen(self, praefix: str = "[DLive]", *, seit: date | None = None,
                        hoechstens: int = 50) -> list[BefehlsMail]:
        """Aufträge im Posteingang finden – nur lesend (PEEK): von den neuesten ``hoechstens`` Nachrichten (seit ``seit``)
        erst die Betreffe, dann nur für „``praefix`` …“ den Inhalt. Nichts wird gelesen markiert, verschoben, gelöscht."""
        with self._imap() as verbindung:
            self._auswaehlen(verbindung, "INBOX", nur_lesen=True)
            kriterien = ("SINCE", f"{seit.day:02d}-{_MONATE_IMAP[seit.month - 1]}-{seit.year}") if seit else ("ALL",)
            daten = self._ok(verbindung.uid("SEARCH", None, *kriterien), "Suche nach DLive-Aufträgen")
            uids = sorted((u for d in daten or [] if isinstance(d, bytes) for u in d.split()), key=int)[-hoechstens:]
            if not uids:
                return []
            daten = self._ok(verbindung.uid("FETCH", b",".join(uids).decode(), _BEFEHL_KOEPFE), "Abruf der Betreffe")
            passend = []
            for meta, roh in _fetch_teile(daten):
                uid = re.search(r"\bUID (\d+)", meta)
                try:
                    betreff = _text(email.message_from_bytes(roh, policy=email.policy.default).get("Subject", ""))
                except _LESEFEHLER:
                    continue
                if uid and betreff.strip().casefold().startswith(praefix.casefold()):
                    passend.append(uid.group(1))
            return [self._befehlsmail(uid, self._roh(verbindung, "INBOX", uid)[0]) for uid in passend]

    @staticmethod
    def _befehlsmail(uid: str, roh: bytes) -> BefehlsMail:
        mail = email.message_from_bytes(roh, policy=email.policy.default)
        try:
            _name, adresse = parseaddr(_text(mail.get("From", "")))
            betreff, kennung = _text(mail.get("Subject", "")).strip(), _text(mail.get("Message-ID", "")).strip()
            pruefungen = [str(z) for z in (mail.get_all("Authentication-Results") or [])]
        except _LESEFEHLER:
            adresse, betreff, kennung, pruefungen = "", "", "", []
        datum = None
        with contextlib.suppress(TypeError, ValueError, IndexError):
            datum = parsedate_to_datetime(str(mail.get("Date"))) if mail.get("Date") else None
        return BefehlsMail(uid=str(uid), nachrichten_id=kennung, absender=adresse.strip().casefold(), betreff=betreff,
                           text=_koerper_text(mail), datum=datum, pruefung=pruefungen[0] if pruefungen else "",
                           eigene_antwort=mail.get(ANTWORT_KENNUNG) is not None)

    def nachrichten(self, ordner: str = "INBOX", anzahl: int = 50) -> list[Kopf]:
        with self._imap() as verbindung:
            return self._koepfe_laden(verbindung, ordner, anzahl)[0]

    def _koepfe_laden(self, verbindung: Any, ordner: str, anzahl: int) -> tuple[list[Kopf], int]:
        anzahl = max(1, min(int(anzahl), _MAX_LISTE))
        self._auswaehlen(verbindung, ordner, nur_lesen=True)
        daten = self._ok(verbindung.uid("SEARCH", None, "ALL"), "Suche im Ordner")
        uids = sorted((u for d in daten or [] if isinstance(d, bytes) for u in d.split()), key=int)
        if not uids:
            return [], 0
        daten = self._ok(verbindung.uid("FETCH", b",".join(uids[-anzahl:]).decode(), _KOPF_ABRUF),
                         "Abruf der Nachrichtenliste")
        koepfe = [k for meta, roh in _fetch_teile(daten) if (k := self._kopf_aus(meta, roh, ordner)) is not None]
        koepfe.sort(key=lambda k: (k.datum is None, -(k.datum.timestamp() if k.datum else 0.0), -int(k.uid)))
        return koepfe, len(uids)

    def _kopf_aus(self, meta: str, roh: bytes, ordner: str) -> Kopf | None:
        uid = re.search(r"\bUID (\d+)", meta)
        if not uid:
            return None
        groesse = re.search(r"\bRFC822\.SIZE (\d+)", meta)
        return self._kopf(email.message_from_bytes(roh, policy=email.policy.default), uid.group(1), ordner,
                          _kennzeichen(meta), int(groesse.group(1)) if groesse else 0)

    @staticmethod
    def _kopf(mail: Any, uid: str, ordner: str, kennzeichen: str, groesse: int) -> Kopf:
        gelesen, markiert = "\\seen" in kennzeichen, "\\flagged" in kennzeichen
        try:
            name, adresse = parseaddr(_text(mail.get("From", "")))
            datum = None
            with contextlib.suppress(TypeError, ValueError, IndexError):
                datum = parsedate_to_datetime(str(mail.get("Date"))) if mail.get("Date") else None
            return Kopf(uid=str(uid), ordner=ordner, betreff=_text(mail.get("Subject", "")) or "(kein Betreff)",
                        absender_name=name, absender_adresse=adresse, an=_text(mail.get("To", "")), datum=datum,
                        gelesen=gelesen, markiert=markiert, groesse=groesse,
                        anhang_vermutet=mail.get_content_type() == "multipart/mixed")
        except _LESEFEHLER:
            return Kopf(uid=str(uid), ordner=ordner, betreff="(Kopfzeilen nicht lesbar)", absender_name="",
                        absender_adresse="", an="", datum=None, gelesen=gelesen, markiert=markiert, groesse=groesse)

    def _roh(self, verbindung: Any, ordner: str, uid: str, *, nur_lesen: bool = True) -> tuple[bytes, str]:
        self._auswaehlen(verbindung, ordner, nur_lesen=nur_lesen)
        daten = self._ok(verbindung.uid("FETCH", str(uid), "(UID FLAGS BODY.PEEK[])"), "Abruf der Nachricht")
        for meta, roh in _fetch_teile(daten):
            return roh, _kennzeichen(meta)
        raise PostfachFehler("Die Nachricht gibt es auf dem Server nicht mehr – bitte die Liste neu abrufen.")

    def nachricht(self, ordner: str, uid: str, *, als_gelesen: bool = False) -> Nachricht:
        """Nachricht mit Text und Anhängen; ``als_gelesen`` markiert sie in derselben Verbindung als gelesen."""
        with self._imap() as verbindung:
            roh, kennzeichen = self._roh(verbindung, ordner, uid, nur_lesen=not als_gelesen)
            if als_gelesen and "\\seen" not in kennzeichen:
                self._ok(verbindung.uid("STORE", str(uid), "+FLAGS", "(\\Seen)"), "Markieren als gelesen")
                kennzeichen += " \\seen"
        mail = email.message_from_bytes(roh, policy=email.policy.default)
        anhaenge = [Anhang(i, _anhang_name(teil, i), teil.get_content_type(), len(_anhang_bytes(teil)))
                    for i, teil in enumerate(_anhang_teile(mail))]
        try:
            weitere = {"cc": _text(mail.get("Cc", "")), "antwort_an": _text(mail.get("Reply-To", "")),
                       "nachrichten_id": _text(mail.get("Message-ID", "")), "referenzen": _text(mail.get("References", ""))}
        except _LESEFEHLER:
            weitere = {}
        return Nachricht(kopf=self._kopf(mail, uid, ordner, kennzeichen, len(roh)), text=_koerper_text(mail),
                         anhaenge=anhaenge, **weitere)

    def anhang_speichern(self, ordner: str, uid: str, index: int, ziel_ordner: Path) -> Path:
        """Anhang in ``ziel_ordner`` speichern – nie über eine vorhandene Datei („Name (2).pdf“). → Pfad."""
        with self._imap() as verbindung:
            roh, _ = self._roh(verbindung, ordner, uid)
        teile = _anhang_teile(email.message_from_bytes(roh, policy=email.policy.default))
        if not 0 <= index < len(teile):
            raise PostfachFehler("Diesen Anhang gibt es nicht mehr – bitte die Nachricht neu öffnen.")
        name, daten = sicherer_dateiname(_anhang_name(teile[index], index)), _anhang_bytes(teile[index])
        stamm, endung = Path(name).stem, Path(name).suffix
        for nummer in range(1, 1000):
            ziel = Path(ziel_ordner) / (name if nummer == 1 else f"{stamm} ({nummer}){endung}")
            try:
                datei = ziel.open("xb")                     # „x“: legt nur neu an, überschreibt nie
            except FileExistsError:
                continue
            except OSError as exc:
                raise PostfachFehler(f"Speichern nicht möglich ({type(exc).__name__}) – ist der Ordner beschreibbar?") from exc
            try:
                with datei:
                    datei.write(daten)
            except OSError as exc:
                with contextlib.suppress(OSError):
                    ziel.unlink()
                raise PostfachFehler("Speichern abgebrochen – ist genug Speicherplatz frei?") from exc
            return ziel
        raise PostfachFehler("Im Zielordner gibt es schon zu viele Dateien mit diesem Namen.")

    # -- Ändern
    def _kennzeichen_setzen(self, ordner: str, uid: str, kennzeichen: str, an: bool) -> None:
        with self._imap() as verbindung:
            self._auswaehlen(verbindung, ordner, nur_lesen=False)
            self._ok(verbindung.uid("STORE", str(uid), "+FLAGS" if an else "-FLAGS", f"({kennzeichen})"), "Markieren")

    def gelesen_setzen(self, ordner: str, uid: str, gelesen: bool = True) -> None:
        self._kennzeichen_setzen(ordner, uid, "\\Seen", gelesen)

    def markieren(self, ordner: str, uid: str, markiert: bool = True) -> None:
        self._kennzeichen_setzen(ordner, uid, "\\Flagged", markiert)

    def _verschieben_mit(self, verbindung: Any, uid: str, ziel: str) -> None:
        if self._faehig(verbindung, "MOVE"):
            self._ok(verbindung.uid("MOVE", str(uid), _quote(ziel)), "Verschieben")
            return
        self._ok(verbindung.uid("COPY", str(uid), _quote(ziel)), "Kopieren")
        self._ok(verbindung.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)"), "Markieren zum Entfernen")
        self._entfernen_mit(verbindung, uid)

    def _entfernen_mit(self, verbindung: Any, uid: str) -> None:
        if self._faehig(verbindung, "UIDPLUS"):
            self._ok(verbindung.uid("EXPUNGE", str(uid)), "Entfernen")
        else:
            self._ok(verbindung.expunge(), "Entfernen")

    def verschieben(self, ordner: str, uid: str, ziel: str) -> None:
        if ziel == ordner:
            return
        with self._imap() as verbindung:
            self._auswaehlen(verbindung, ordner, nur_lesen=False)
            self._verschieben_mit(verbindung, uid, ziel)

    def archivieren(self, ordner: str, uid: str) -> str:
        """→ Anzeigename des Archivordners. Ohne Archivordner: PostfachFehler (die Oberfläche bietet „archiv_anlegen“)."""
        archiv = self.ordner_mit_rolle("archive")
        if archiv is None:
            raise PostfachFehler("Dieses Postfach hat keinen Archivordner.")
        self.verschieben(ordner, uid, archiv.name)
        return archiv.anzeige

    def loeschen(self, ordner: str, uid: str) -> str:
        """In den Papierkorb verschieben; liegt die Nachricht schon dort, endgültig löschen (vorher fragt die
        Oberfläche). → „papierkorb“ bzw. „endgueltig“."""
        papierkorb = self.ordner_mit_rolle("trash")
        if papierkorb is None:
            raise PostfachFehler("Dieses Postfach hat keinen Papierkorb – zur Sicherheit wird nichts endgültig gelöscht.")
        if papierkorb.name != ordner:
            self.verschieben(ordner, uid, papierkorb.name)
            return "papierkorb"
        with self._imap() as verbindung:
            self._auswaehlen(verbindung, ordner, nur_lesen=False)
            self._ok(verbindung.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)"), "Löschen")
            self._entfernen_mit(verbindung, uid)
        return "endgueltig"

    # -- Schreiben
    def antwort_entwurf(self, nachricht: Nachricht, *, an_alle: bool = False) -> Entwurf:
        k = nachricht.kopf
        cc = ""
        if an_alle:
            ausnahmen = {self.config.adresse.casefold(), k.absender_adresse.casefold()}
            weitere = [adresse_text(n, a) for n, a in getaddresses([k.an, nachricht.cc]) if a and a.casefold() not in ausnahmen]
            cc = ", ".join(dict.fromkeys(weitere))
        datum = k.datum.strftime("%d.%m.%Y um %H:%M") if k.datum else "einem früheren Zeitpunkt"
        zitat = "\n".join(f"> {z}" for z in nachricht.text.splitlines())
        return Entwurf(an=nachricht.antwort_an or k.absender, cc=cc, betreff=betreff_mit("Re", k.betreff),
                       text=f"\n\nAm {datum} schrieb {k.absender}:\n{zitat}", antwort_auf_id=nachricht.nachrichten_id,
                       referenzen=" ".join(t for t in (nachricht.referenzen, nachricht.nachrichten_id) if t))

    def weiterleiten_entwurf(self, nachricht: Nachricht) -> Entwurf:
        k = nachricht.kopf
        zeilen = [f"Von: {k.absender}", f"Datum: {k.datum.strftime('%d.%m.%Y %H:%M') if k.datum else '–'}",
                  f"Betreff: {k.betreff}", f"An: {k.an}"] + ([f"Cc: {nachricht.cc}"] if nachricht.cc else [])
        return Entwurf(an="", betreff=betreff_mit("Fwd", k.betreff),
                       text="\n\n---------- Weitergeleitete Nachricht ----------\n" + "\n".join(zeilen)
                            + "\n\n" + nachricht.text,
                       weiterleiten_von=(k.ordner, k.uid) if nachricht.anhaenge else None)

    def _nachricht_bauen(self, entwurf: Entwurf) -> tuple[EmailMessage, list[str]]:
        an, cc, bcc = _adressen(entwurf.an), _adressen(entwurf.cc), _adressen(entwurf.bcc)
        if not an:
            raise PostfachFehler("Bitte mindestens einen Empfänger unter „An“ eingeben.")
        if "\n" in entwurf.betreff or "\r" in entwurf.betreff:
            raise PostfachFehler("Der Betreff darf keine Zeilenumbrüche enthalten.")
        mail = EmailMessage()
        mail["From"] = self.config.adresse
        mail["To"] = ", ".join(adresse_text(n, a) for n, a in an)
        if cc:
            mail["Cc"] = ", ".join(adresse_text(n, a) for n, a in cc)
        mail["Subject"] = entwurf.betreff
        mail["Date"] = formatdate(localtime=True)
        mail["Message-ID"] = make_msgid(domain=self.config.adresse.rsplit("@", 1)[-1])
        if entwurf.antwort_auf_id:
            mail["In-Reply-To"] = entwurf.antwort_auf_id
            mail["References"] = entwurf.referenzen or entwurf.antwort_auf_id
        for name, wert in entwurf.kopfzeilen.items():
            if any(z in f"{name}{wert}" for z in "\r\n") or not re.fullmatch(r"[A-Za-z0-9-]+", name):
                raise PostfachFehler("Ungültige Kopfzeile.")
            mail[name] = wert
        mail.set_content(entwurf.text)
        for pfad in map(Path, entwurf.anhaenge):
            if not pfad.is_file():
                raise PostfachFehler(f"Anhang nicht gefunden: {pfad.name}")
            haupt, _, unter = (mimetypes.guess_type(pfad.name)[0] or "application/octet-stream").partition("/")
            mail.add_attachment(pfad.read_bytes(), maintype=haupt, subtype=unter, filename=pfad.name)
        if entwurf.weiterleiten_von is not None:
            with self._imap() as verbindung:
                roh, _ = self._roh(verbindung, *entwurf.weiterleiten_von)
            for i, teil in enumerate(_anhang_teile(email.message_from_bytes(roh, policy=email.policy.default))):
                haupt, _, unter = teil.get_content_type().partition("/")
                if haupt in ("message", "multipart"):
                    haupt, unter = "application", "octet-stream"
                mail.add_attachment(_anhang_bytes(teil), maintype=haupt, subtype=unter,
                                    filename=sicherer_dateiname(_anhang_name(teil, i)))
        return mail, [a for _n, a in an + cc + bcc]

    def senden(self, entwurf: Entwurf) -> str:
        """Nachricht per SMTP senden (nur nach Bestätigung des Nutzers aufrufen) und in „Gesendet“ ablegen.
        → Hinweis für die Statuszeile."""
        mail, empfaenger = self._nachricht_bauen(entwurf)
        try:
            verbindung = self._smtp_verbinder()
        except smtplib.SMTPAuthenticationError as exc:
            raise PostfachFehler("Anmeldung beim Postausgangsserver abgelehnt – bitte (App-)Passwort prüfen."
                                 + self._anmelde_hinweis()) from exc
        except (smtplib.SMTPException, OSError) as exc:
            host, port = smtp_server(self.config)
            raise PostfachFehler(f"Keine Verbindung zum Postausgangsserver {host}:{port}.") from exc
        try:
            abgelehnt = verbindung.send_message(mail, to_addrs=empfaenger)
        except smtplib.SMTPRecipientsRefused as exc:
            raise PostfachFehler("Der Server hat alle Empfänger abgelehnt – bitte die Adressen prüfen.") from exc
        except smtplib.SMTPSenderRefused as exc:
            raise PostfachFehler("Der Server hat die Absenderadresse abgelehnt – stimmt die Adresse des Kontos?") from exc
        except smtplib.SMTPResponseException as exc:
            meldung = exc.smtp_error.decode("utf-8", "replace") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
            raise PostfachFehler(f"Der Server hat die Nachricht abgelehnt ({exc.smtp_code} {_text(meldung)[:100]}).") from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise PostfachFehler(f"Senden fehlgeschlagen ({type(exc).__name__}) – bitte erneut versuchen.") from exc
        finally:
            with contextlib.suppress(Exception):
                verbindung.quit()
        hinweis = "Gesendet."
        if abgelehnt:
            hinweis = "Gesendet – aber nicht zugestellt an: " + ", ".join(abgelehnt)
        if "gmail" in self.config.imap_host.casefold():           # Gmail legt die Kopie selbst ab
            return hinweis
        try:
            gesendet = self.ordner_mit_rolle("sent")
            if gesendet is None:
                return hinweis + " (Kein Ordner „Gesendet“ gefunden – keine Kopie abgelegt.)"
            kopie = copy.deepcopy(mail)
            if entwurf.bcc.strip():
                kopie["Bcc"] = ", ".join(adresse_text(n, a) for n, a in _adressen(entwurf.bcc))   # nur in der eigenen Kopie
            with self._imap() as imap:
                self._ok(imap.append(_quote(gesendet.name), "(\\Seen)", imaplib.Time2Internaldate(time.time()),
                                     kopie.as_bytes()), "Ablegen in „Gesendet“")
        except PostfachFehler:
            hinweis += " (Kopie in „Gesendet“ konnte nicht abgelegt werden.)"
        return hinweis
