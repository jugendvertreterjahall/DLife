"""E37 F5 (12.12.2026): Jarvis bearbeitet „[DLive]“-Mails, solange DLive läuft.

Grundsatz: Eine Mail ist eine Eingabequelle, kein vertrauenswürdiger Systembefehl. Deshalb gilt:

* Als Auftrag zählt nur eine Nachricht mit Betreff „[DLive] …“ vom eingetragenen Absender (Standard: die eigene
  Adresse). Alles andere wird still übergangen – auch nicht protokolliert.
* Automatisch ausgeführt wird nur, wenn der Absender BESTÄTIGT ist: durch die Prüfung des eigenen Mailanbieters
  (DMARC/DKIM in der obersten „Authentication-Results“-Zeile, die vom eigenen Anbieter stammen muss) oder durch den
  persönlichen Befehlscode in den ersten Zeilen („Code: ABCD-EFGH“). Sonst wartet der Auftrag in DLive auf Bestätigung.
  Meldet der Anbieter einen gefälschten Absender (DMARC fail), wird abgewiesen.
* Automatisch nur Harmloses: ToDo, Termin, Notiz und die bisherigen festen Befehle (Todo/Termin/Notiz/Habit) anlegen,
  Übersichten zu ToDos/Terminen beantworten. Ändern, Erledigen, Löschen und Anhängen warten immer auf Bestätigung in
  DLive. Dateien, Desktopsteuerung, Programmierung, Web und Versand an andere: per Mail nie.
* Aus der Mail wird nichts als Code ausgeführt: Der Text geht nur an die feste Erkennung von Jarvis
  (``direct_action_for_request``); was sie nicht eindeutig erkennt, liegt in DLive für den Jarvis-Chat bereit.
* Keine Doppelverarbeitung: Message-ID (gemeinsam mit der bisherigen Befehlsverarbeitung), VOR dem Ausführen vermerkt.
  Aufträge von vor dem Einschalten (bzw. älter als 7 Tage beim Prüfen von Hand) werden nie ausgeführt. Höchstens 10 je
  Durchlauf. Antworten von DLive (Kennung ``X-DLive-Antwort``, Betreff „Re: …“) gelten nie als Auftrag.
* Ehrliches Ergebnis: erledigt / teilweise / fehlgeschlagen / wartet auf Bestätigung / Rückfrage / nicht ausgeführt /
  abgelehnt. Die Antwort geht nur an den eingetragenen Absender – nie an „Reply-To“.

Architektur: reine Logik ohne Oberfläche und ohne Netz. Abrufen und Senden übernimmt der Aufrufer (heute die
Oberfläche im Hintergrund, später ggf. ein Dienst); das Ausführen bekommt der Dienst als ``Ausfuehrer`` übergeben
(in DLive: im Hauptthread).
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

ERLEDIGT = "erledigt"
TEILWEISE = "teilweise"
FEHLGESCHLAGEN = "fehlgeschlagen"
WARTET = "wartet auf Bestätigung"
RUECKFRAGE = "Rückfrage"
NICHT_AUSGEFUEHRT = "nicht ausgeführt"
ABGELEHNT = "abgelehnt"
SYMBOL = {ERLEDIGT: "✓", TEILWEISE: "◐", FEHLGESCHLAGEN: "✗", WARTET: "⏸", RUECKFRAGE: "?", NICHT_AUSGEFUEHRT: "…",
          ABGELEHNT: "⛔"}

BESTAETIGT, UNBEKANNT, GEFAELSCHT = "bestätigt", "unbekannt", "gefälscht"

AUTOMATISCH = frozenset({"create_todo", "create_calendar_event", "create_note"})
MIT_BESTAETIGUNG = frozenset({"complete_todo", "update_todo", "delete_todo", "update_appointment", "complete_appointment",
                              "delete_appointment", "append_to_note", "delete_note", "add_learning_steps"})
STRUKTURIERT = frozenset({"todo", "kalender", "termin", "notiz", "habit"})        # bisherige feste Befehle
ALLGEMEIN = frozenset({"", "jarvis", "auftrag", "frage", "bitte", "aufgabe"})       # Auftrag steht dann im Text
HOECHSTENS_JE_DURCHLAUF = 10
MANUELL_TAGE = 7
VERLAUF_HOECHSTENS = 200

_CODE_ZEICHEN = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"                 # ohne 0/O und 1/I
_CODE_ZEILE = re.compile(r"^\s*(?:befehls)?code\s*[:=]\s*([A-Za-z0-9-]{4,24})\s*$", re.IGNORECASE)
_SIGNATUR = re.compile(r"^(?:--\s*$|gesendet (?:von|mit)\b|von meinem \S+ gesendet|sent from my\b)", re.IGNORECASE)
# Anbieter, deren Prüfzeile unter anderem Namen steht als die Domain des Postfachs
_PRUEFER_ALIAS = {
    "gmail.com": {"google.com"}, "googlemail.com": {"google.com"},
    "outlook.com": {"outlook.com", "microsoft.com"}, "hotmail.com": {"outlook.com", "microsoft.com"},
    "hotmail.de": {"outlook.com", "microsoft.com"}, "live.com": {"outlook.com", "microsoft.com"},
    "live.de": {"outlook.com", "microsoft.com"}, "outlook.de": {"outlook.com", "microsoft.com"},
    "office365.com": {"outlook.com", "microsoft.com"},
    "gmx.de": {"gmx.net"}, "gmx.at": {"gmx.net"}, "gmx.ch": {"gmx.net"},
    "icloud.com": {"apple.com", "icloud.com"}, "me.com": {"apple.com", "icloud.com"},
}
_AKTION = {"complete_todo": "ToDo als erledigt markieren", "update_todo": "ToDo ändern", "delete_todo": "ToDo löschen",
           "update_appointment": "Termin ändern", "complete_appointment": "Termin als erledigt markieren",
           "delete_appointment": "Termin löschen", "append_to_note": "Text an eine Notiz anhängen",
           "delete_note": "Notiz löschen", "add_learning_steps": "Lernschritte hinzufügen"}


# ------------------------------------------------------------------ Prüfungen
def _basis(host: str) -> str:
    teile = [t for t in str(host).casefold().strip().strip(".").split(".") if t]
    return ".".join(teile[-2:]) if len(teile) >= 2 else ""


def pruefer(imap_host: str, adresse: str) -> set[str]:
    """Domains, deren „Authentication-Results“-Zeile zählt: der eigene Anbieter (IMAP-Server, Adresse) samt Aliasen."""
    menge: set[str] = set()
    for domain in (_basis(imap_host), str(adresse).rpartition("@")[2].casefold().strip()):
        if domain:
            menge |= {domain, *_PRUEFER_ALIAS.get(domain, set())}
    return menge


def _passt(geprueft: str, domain: str) -> bool:
    g = geprueft.strip().strip("@").casefold()
    return bool(g) and (g == domain or domain.endswith("." + g) or g.endswith("." + domain))


def echtheit(pruefung: str, absender: str, vertraut: Iterable[str]) -> str:
    """Bewertet die OBERSTE „Authentication-Results“-Zeile. Sie zählt nur, wenn sie vom eigenen Anbieter stammt
    (authserv-id), denn darunter liegende Zeilen kann jeder Absender selbst mitschicken."""
    text = " ".join(str(pruefung).split()).casefold()
    domain = str(absender).rpartition("@")[2].casefold().strip()
    if not text or not domain:
        return UNBEKANNT
    kennung = (text.split(";", 1)[0].split() or [""])[0]
    if "=" in kennung or not any(kennung == v or kennung.endswith("." + v) for v in vertraut if v):
        return UNBEKANNT
    teile = [t.strip() for t in text.split(";")[1:]]
    if any(re.match(r"dmarc\s*=\s*fail\b", t) for t in teile):
        return GEFAELSCHT
    for teil in teile:
        if re.match(r"dmarc\s*=\s*pass\b", teil):
            von = re.search(r"header\.from\s*=\s*([^\s;]+)", teil)
            if von is None or _passt(von.group(1), domain):
                return BESTAETIGT
        if re.match(r"dkim\s*=\s*pass\b", teil):
            d = re.search(r"header\.(?:d|i)\s*=\s*@?([^\s;]+)", teil)
            if d and _passt(d.group(1).rpartition("@")[2], domain):
                return BESTAETIGT
    return UNBEKANNT


def code_erzeugen() -> str:
    roh = "".join(secrets.choice(_CODE_ZEICHEN) for _ in range(8))
    return f"{roh[:4]}-{roh[4:]}"


def _code_norm(code: str) -> str:
    return str(code).replace("-", "").replace(" ", "").upper()


def code_entnehmen(text: str, code: str) -> tuple[bool, str]:
    """(Befehlscode richtig?, Text ohne Codezeile). Gesucht wird nur in den ersten drei nicht leeren Zeilen."""
    zeilen = str(text).splitlines()
    gesehen = 0
    for i, zeile in enumerate(zeilen):
        if not zeile.strip():
            continue
        gesehen += 1
        treffer = _CODE_ZEILE.match(zeile)
        if treffer:
            richtig = bool(code) and hmac.compare_digest(_code_norm(treffer.group(1)), _code_norm(code))
            return richtig, "\n".join(zeilen[:i] + zeilen[i + 1:])
        if gesehen >= 3:
            break
    return False, str(text)


def betreff_rest(betreff: str, praefix: str = "[DLive]") -> str:
    betreff = " ".join(str(betreff).split())
    return betreff[len(praefix):].strip(" :–-") if betreff.casefold().startswith(praefix.casefold()) else ""


def erster_absatz(text: str) -> str:
    """Erster Absatz der Nachricht – ohne Zitate und Signatur."""
    zeilen: list[str] = []
    for zeile in str(text).splitlines():
        sauber = zeile.strip()
        if sauber.startswith(">") or _SIGNATUR.match(sauber):
            break
        if not sauber:
            if zeilen:
                break
            continue
        zeilen.append(sauber)
    return " ".join(zeilen)[:1000]


def auftragstext(rest: str, text: str) -> str:
    """Der Auftrag steht im Betreff nach „[DLive]“ – bei „[DLive]“ allein oder „[DLive] Jarvis“ im ersten Absatz.
    Bei Notizen gehört der erste Absatz als Inhalt dazu."""
    absatz = erster_absatz(text)
    if rest.casefold() in ALLGEMEIN:
        return absatz
    if absatz and re.match(r"(?:neue\s+)?notiz|notier", rest, re.IGNORECASE):
        return f"{rest} {absatz}"
    return rest


def kennung_von(mail: Any) -> str:
    if getattr(mail, "nachrichten_id", ""):
        return str(mail.nachrichten_id).strip()
    basis = f"{mail.absender}|{mail.betreff}|{mail.datum or ''}|{str(mail.text)[:200]}"
    return "sha256:" + hashlib.sha256(basis.encode("utf-8", "ignore")).hexdigest()


def _lokal(zeitpunkt: datetime) -> datetime:
    return zeitpunkt.astimezone().replace(tzinfo=None) if zeitpunkt.tzinfo else zeitpunkt


def _datum_de(iso: Any) -> str:
    try:
        return date.fromisoformat(str(iso)[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return str(iso)


def erfolgsmeldung(werkzeug: str, argumente: dict, ergebnis: dict) -> str:
    """Deutsche Rückmeldung aus dem tatsächlichen Ergebnis des Werkzeugs (nicht aus der Absicht)."""
    wert = ergebnis.get("result")
    titel = (wert.get("titel") if isinstance(wert, dict) else None) or argumente.get("titel") or ""
    if werkzeug == "create_todo":
        teile = [f"ToDo angelegt: „{titel}“"]
        if argumente.get("datum"):
            teile.append(f"fällig am {_datum_de(argumente['datum'])}" + (f" um {argumente['uhrzeit']}"
                                                                          if argumente.get("uhrzeit") else ""))
        if argumente.get("erinnerung"):
            teile.append(f"Erinnerung {argumente['erinnerung']}")
        return ", ".join(teile) + "."
    if werkzeug == "create_calendar_event":
        quelle = wert if isinstance(wert, dict) else argumente
        zeit = quelle.get("startzeit") or argumente.get("startzeit") or ""
        tag = f"{quelle['wochentag']}, " if quelle.get("wochentag") else ""
        return f"Termin angelegt: „{titel}“ am {tag}{_datum_de(quelle.get('datum', ''))}" + (f" um {zeit}" if zeit else "") + "."
    if werkzeug == "create_note":
        return f"Notiz angelegt: „{titel}“."
    if isinstance(wert, dict) and wert.get("text"):
        return str(wert["text"])
    return "Erledigt."


def beschreibung(werkzeug: str, argumente: dict) -> str:
    ziel = next((str(argumente[k]) for k in ("titel", "todo_id", "termin_id", "note_id", "plan_id") if argumente.get(k)), "")
    return _AKTION.get(werkzeug, werkzeug) + (f" („{ziel}“)" if ziel else "")


# ------------------------------------------------------------------ Datenklassen
@dataclass
class Vorgang:
    mail: Any                    # BefehlsMail
    kennung: str
    text: str                    # Nachrichtentext ohne Codezeile
    bestaetigt: bool
    echtheit: str
    praefix: str = "[DLive]"


@dataclass
class Ergebnis:
    kennung: str
    betreff: str
    status: str
    meldung: str
    zeit: str
    antwort: str = ""            # „gesendet“ bzw. Grund, warum nicht
    bestaetigung: str = ""       # ID einer offenen Bestätigung


@dataclass
class Bestaetigung:
    id: str
    kennung: str
    betreff: str
    art: str                     # „werkzeug“ | „auftrag“ (Absender unbestätigt) | „jarvis“ (für den Jarvis-Chat)
    beschreibung: str
    text: str = ""
    werkzeug: str = ""
    argumente: dict = field(default_factory=dict)
    praefix: str = "[DLive]"
    erstellt: str = ""


@dataclass
class Ausfuehrer:
    """Was DLive ausführen kann – vom Aufrufer gestellt (in DLive im Hauptthread)."""
    werkzeug: Callable[[str, dict, str], dict]               # (Werkzeug, Argumente, Auftrag) → execute_result
    erkennen: Callable[[str], dict | None]                    # feste Erkennung von Jarvis (direct_action_for_request)
    uebersicht: Callable[[str], str | None]                   # Übersicht zu ToDos/Terminen oder None
    strukturiert: Callable[[str, str], tuple[bool, str]]      # bisherige feste Befehle: (Betreff, Text) → (ok, Meldung)


# ------------------------------------------------------------------ Dienst
class MailAuftraege:
    def __init__(self, ordner: Path, *, verarbeitet: Callable[[str], bool], vermerken: Callable[[str], None],
                 jetzt: Callable[[], datetime] = datetime.now):
        self._ordner = Path(ordner)
        self._verarbeitet, self._vermerken, self._jetzt = verarbeitet, vermerken, jetzt

    # -- Dateien (atomar; nur aus einem Thread benutzen)
    def _pfad(self, name: str) -> Path:
        return self._ordner / f"auftraege_{name}.json"

    def _lesen(self, name: str, standard: Any) -> Any:
        try:
            return json.loads(self._pfad(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return standard

    def _schreiben(self, name: str, daten: Any) -> None:
        self._ordner.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._ordner, prefix=f".auftraege_{name}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as datei:
                json.dump(daten, datei, ensure_ascii=False, indent=1)
            os.replace(tmp, self._pfad(name))
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    # -- Einstellungen
    @property
    def einstellungen(self) -> dict:
        werte = self._lesen("einstellungen", {})
        return werte if isinstance(werte, dict) else {}

    @property
    def automatisch(self) -> bool:
        return bool(self.einstellungen.get("automatisch"))

    @property
    def intervall_minuten(self) -> int:
        try:
            return max(1, min(60, int(self.einstellungen.get("intervall_minuten", 5))))
        except (TypeError, ValueError):
            return 5

    @property
    def aktiv_seit(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.einstellungen["aktiv_seit"])
        except (KeyError, TypeError, ValueError):
            return None

    def einschalten(self) -> None:
        """Ab jetzt automatisch – ältere Aufträge im Posteingang werden NICHT nachträglich ausgeführt."""
        werte = self.einstellungen
        werte.update(automatisch=True, aktiv_seit=self._jetzt().replace(microsecond=0).isoformat())
        self._schreiben("einstellungen", werte)

    def ausschalten(self) -> None:
        werte = self.einstellungen
        werte["automatisch"] = False
        self._schreiben("einstellungen", werte)

    def _grenze(self) -> datetime:
        if self.automatisch and self.aktiv_seit:
            return self.aktiv_seit
        return self._jetzt() - timedelta(days=MANUELL_TAGE)

    def abruf_seit(self) -> date:
        return self._grenze().date()

    # -- Prüfen
    def vorbereiten(self, mails: Iterable[Any], *, erlaubter_absender: str, vertraut: Iterable[str], code: str,
                    praefix: str = "[DLive]") -> list[Vorgang]:
        """Filtert und prüft – führt nichts aus. Fremde Mails werden still übergangen."""
        erlaubt, grenze, vertraut = str(erlaubter_absender).strip().casefold(), self._grenze(), set(vertraut)
        vorgaenge: list[Vorgang] = []
        for mail in sorted(mails, key=lambda m: (m.datum is None, _lokal(m.datum) if m.datum else datetime.min)):
            if mail.eigene_antwort or not " ".join(str(mail.betreff).split()).casefold().startswith(praefix.casefold()):
                continue
            if not erlaubt or mail.absender != erlaubt:
                continue
            kennung = kennung_von(mail)
            if self._verarbeitet(kennung):
                continue
            if mail.datum is None or _lokal(mail.datum) < grenze:
                self._vermerken(kennung)          # vor dem Einschalten bzw. zu alt: nie ausführen, auch später nicht
                continue
            if len(vorgaenge) >= HOECHSTENS_JE_DURCHLAUF:
                break                              # der Rest kommt im nächsten Durchlauf
            code_richtig, text = code_entnehmen(mail.text, code)
            echt = echtheit(mail.pruefung, mail.absender, vertraut)
            vorgaenge.append(Vorgang(mail=mail, kennung=kennung, text=text, echtheit=echt, praefix=praefix,
                                     bestaetigt=echt == BESTAETIGT or (code_richtig and echt != GEFAELSCHT)))
        return vorgaenge

    # -- Ausführen
    def bearbeiten(self, vorgang: Vorgang, ausfuehrer: Ausfuehrer) -> Ergebnis:
        self._vermerken(vorgang.kennung)          # VOR dem Ausführen: ein Absturz darf nie doppelt ausführen
        betreff = " ".join(str(vorgang.mail.betreff).split())
        if vorgang.echtheit == GEFAELSCHT:
            return self._festhalten(vorgang.kennung, betreff, ABGELEHNT,
                                    "Abgewiesen: Laut Prüfung deines Mailanbieters ist der Absender gefälscht. "
                                    "Nichts ausgeführt.")
        if not vorgang.bestaetigt:
            offen = self._offen_anlegen(vorgang.kennung, betreff, "auftrag",
                                        "Absender nicht sicher bestätigt – Auftrag trotzdem ausführen?",
                                        text=vorgang.text, praefix=vorgang.praefix)
            return self._festhalten(vorgang.kennung, betreff, WARTET,
                                    "Wartet auf deine Bestätigung in DLive: Der Absender ist nicht sicher bestätigt "
                                    "(keine Bestätigung durch deinen Mailanbieter, kein Befehlscode). Nichts ausgeführt.",
                                    offen.id)
        status, meldung, offen = self._ausfuehren(vorgang.kennung, betreff, vorgang.text, vorgang.praefix, ausfuehrer)
        return self._festhalten(vorgang.kennung, betreff, status, meldung, offen.id if offen else "")

    def _ausfuehren(self, kennung: str, betreff: str, text: str, praefix: str,
                    ausfuehrer: Ausfuehrer) -> tuple[str, str, Bestaetigung | None]:
        rest = betreff_rest(betreff, praefix)
        if rest.casefold() in STRUKTURIERT:
            try:
                ok, meldung = ausfuehrer.strukturiert(betreff, text)
            except Exception as exc:  # noqa: BLE001 – ehrliche Rückmeldung statt Absturz
                ok, meldung = False, f"Fehlgeschlagen: {exc}"
            return (ERLEDIGT if ok else FEHLGESCHLAGEN), meldung, None
        auftrag = auftragstext(rest, text)
        if not auftrag:
            return (NICHT_AUSGEFUEHRT, ("Kein Auftrag erkannt – schreib ihn in den Betreff nach „[DLive]“, z. B. "
                                       "„[DLive] Erinnere mich morgen um 9 Uhr an den Zahnarzt“."), None)
        try:
            uebersicht = ausfuehrer.uebersicht(auftrag)
        except Exception:  # noqa: BLE001 – dann eben keine Übersicht
            uebersicht = None
        if uebersicht:
            return ERLEDIGT, uebersicht, None
        try:
            erkannt = ausfuehrer.erkennen(auftrag)
        except Exception:  # noqa: BLE001
            erkannt = None
        if not erkannt:
            offen = self._offen_anlegen(kennung, betreff, "jarvis", "Auftrag im Jarvis-Chat bearbeiten", text=auftrag,
                                        praefix=praefix)
            return (NICHT_AUSGEFUEHRT, ("Diesen Auftrag führt Jarvis per Mail nicht selbst aus (mehrere Schritte, "
                                       "Änderungen oder eine Frage an die KI). Er liegt in DLive bereit – dort mit "
                                       "„In Jarvis öffnen“ starten."), offen)
        if erkannt.get("kind") == "clarification":
            frage = erkannt.get("prompt") or "Bitte beschreib den Auftrag genauer."
            return RUECKFRAGE, f"Rückfrage von Jarvis: {frage} Schick den Auftrag bitte vollständig neu.", None
        werkzeug, argumente = str(erkannt.get("tool_name") or ""), dict(erkannt.get("arguments") or {})
        if erkannt.get("kind") == "execute" and werkzeug in AUTOMATISCH:
            status, meldung = self._werkzeug(werkzeug, argumente, auftrag, ausfuehrer)
            return status, meldung, None
        if erkannt.get("kind") == "execute" and werkzeug in MIT_BESTAETIGUNG:
            offen = self._offen_anlegen(kennung, betreff, "werkzeug", beschreibung(werkzeug, argumente), text=auftrag,
                                        werkzeug=werkzeug, argumente=argumente, praefix=praefix)
            return (WARTET, (f"Wartet auf deine Bestätigung in DLive: {offen.beschreibung}. Ändern, Erledigen und "
                             "Löschen führt Jarvis per Mail nie ohne Bestätigung aus."), offen)
        return ABGELEHNT, f"Per Mail nicht erlaubt ({werkzeug or 'unbekannte Aktion'}). Nichts ausgeführt.", None

    @staticmethod
    def _werkzeug(werkzeug: str, argumente: dict, auftrag: str, ausfuehrer: Ausfuehrer) -> tuple[str, str]:
        try:
            ergebnis = ausfuehrer.werkzeug(werkzeug, argumente, auftrag)
        except Exception as exc:  # noqa: BLE001
            return FEHLGESCHLAGEN, f"Fehlgeschlagen: {exc}"
        if ergebnis.get("success") is True and ergebnis.get("status") == "success":
            return ERLEDIGT, erfolgsmeldung(werkzeug, argumente, ergebnis)
        if ergebnis.get("status") == "partial":
            return TEILWEISE, f"Nur teilweise erledigt: {erfolgsmeldung(werkzeug, argumente, ergebnis)}"
        fehler = ergebnis.get("error") or {}
        return FEHLGESCHLAGEN, f"Fehlgeschlagen: {fehler.get('message') or 'ohne Angabe des Grundes'}"

    # -- Bestätigungen
    def offene(self) -> list[Bestaetigung]:
        liste = self._lesen("bestaetigungen", [])
        return [Bestaetigung(**e) for e in liste if isinstance(e, dict)] if isinstance(liste, list) else []

    def _offen_anlegen(self, kennung: str, betreff: str, art: str, text_beschreibung: str, **weiteres: Any) -> Bestaetigung:
        offen = Bestaetigung(id=uuid.uuid4().hex[:12], kennung=kennung, betreff=betreff, art=art,
                             beschreibung=text_beschreibung, erstellt=self._jetzt().replace(microsecond=0).isoformat(),
                             **weiteres)
        self._schreiben("bestaetigungen", [*map(asdict, self.offene()), asdict(offen)])
        return offen

    def _entnehmen(self, offen_id: str) -> Bestaetigung | None:
        liste = self.offene()
        treffer = next((b for b in liste if b.id == offen_id), None)
        if treffer is not None:
            self._schreiben("bestaetigungen", [asdict(b) for b in liste if b.id != offen_id])
        return treffer

    def bestaetigen(self, offen_id: str, ausfuehrer: Ausfuehrer) -> Ergebnis | None:
        """Vom Nutzer in DLive bestätigt → jetzt ausführen (bei „jarvis“: ``jarvis_uebernehmen``)."""
        offen = next((b for b in self.offene() if b.id == offen_id and b.art != "jarvis"), None)
        if offen is None or self._entnehmen(offen_id) is None:
            return None
        if offen.art == "werkzeug":
            status, meldung = self._werkzeug(offen.werkzeug, offen.argumente, offen.text, ausfuehrer)
            neu = None
        else:
            status, meldung, neu = self._ausfuehren(offen.kennung, offen.betreff, offen.text, offen.praefix, ausfuehrer)
        return self._festhalten(offen.kennung, offen.betreff, status, "Nach deiner Bestätigung: " + meldung,
                                neu.id if neu else "")

    def verwerfen(self, offen_id: str) -> Ergebnis | None:
        offen = self._entnehmen(offen_id)
        if offen is None:
            return None
        return self._festhalten(offen.kennung, offen.betreff, ABGELEHNT, "Von dir verworfen – nichts ausgeführt.")

    def jarvis_uebernehmen(self, offen_id: str) -> str | None:
        """Text für den Jarvis-Chat; dort entscheidest du wie bei jeder Chat-Anfrage selbst (mit allen Rückfragen)."""
        offen = next((b for b in self.offene() if b.id == offen_id and b.art == "jarvis"), None)
        if offen is None or self._entnehmen(offen_id) is None:
            return None
        self._festhalten(offen.kennung, offen.betreff, NICHT_AUSGEFUEHRT, "An den Jarvis-Chat übergeben.")
        return offen.text

    # -- Verlauf und Antwort
    def verlauf(self, anzahl: int = 50) -> list[Ergebnis]:
        liste = self._lesen("verlauf", [])
        return [Ergebnis(**e) for e in liste[:anzahl] if isinstance(e, dict)] if isinstance(liste, list) else []

    def _festhalten(self, kennung: str, betreff: str, status: str, meldung: str, offen_id: str = "") -> Ergebnis:
        ergebnis = Ergebnis(kennung=kennung, betreff=betreff, status=status, meldung=meldung,
                            zeit=self._jetzt().replace(microsecond=0).isoformat(), bestaetigung=offen_id)
        alt = self._lesen("verlauf", [])
        self._schreiben("verlauf", [asdict(ergebnis), *(alt if isinstance(alt, list) else [])][:VERLAUF_HOECHSTENS])
        return ergebnis

    def antwort_vermerken(self, ergebnis: Ergebnis, vermerk: str) -> None:
        liste = self._lesen("verlauf", [])
        for eintrag in liste if isinstance(liste, list) else []:
            if eintrag.get("kennung") == ergebnis.kennung and eintrag.get("zeit") == ergebnis.zeit:
                eintrag["antwort"] = vermerk
                break
        self._schreiben("verlauf", liste)

    @staticmethod
    def antwort(ergebnis: Ergebnis, *, an: str) -> Any:
        """Antwort NUR an den eingetragenen Absender (nie „Reply-To“); trägt die Kennung gegen Mail-Schleifen."""
        from mail.postfach import ANTWORT_KENNUNG, Entwurf
        betreff = " ".join(f"Re: {ergebnis.betreff} – {ergebnis.status}".split())[:200]
        text = (f"{SYMBOL.get(ergebnis.status, '')} {ergebnis.status[:1].upper()}{ergebnis.status[1:]}\n\n"
                f"{ergebnis.meldung}\n\n— Jarvis (DLive), automatische Antwort. Ändern, Erledigen und Löschen führt "
                "Jarvis per Mail nur nach deiner Bestätigung in DLive aus.")
        return Entwurf(an=an, betreff=betreff, text=text, kopfzeilen={ANTWORT_KENNUNG: "1"},
                       antwort_auf_id=ergebnis.kennung if ergebnis.kennung.startswith("<") else "")
