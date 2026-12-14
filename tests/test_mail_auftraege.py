"""E37 F5 (12.12.2026): Jarvis bearbeitet „[DLive]“-Mails – Sicherheit vor Komfort.

Eine Mail ist eine Eingabequelle, kein Systembefehl: Geprüft werden Absender und Echtheit (Prüfzeile des EIGENEN
Anbieters oder Befehlscode), dass automatisch nur Harmloses läuft, Kritisches auf Bestätigung wartet, nichts doppelt
oder aus alten Mails ausgeführt wird, Antworten nur an die eigene Adresse gehen und der Abruf nichts am Postfach ändert.
Alle Mails und Adressen sind erfunden; Werkzeuge sind Attrappen.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta

import pytest
from test_postfach import FakeImap, FakeSmtp, _mail

from mail.config import MailConfig
from mail.postfach import ANTWORT_KENNUNG, BefehlsMail, Postfach
from src.application.services import mail_auftraege as ma

ICH = "ich@web.de"
KONFIG = MailConfig(adresse=ICH, passwort="erfundenes-passwort", imap_host="imap.web.de", erlaubter_absender=ICH)
VERTRAUT = ma.pruefer(KONFIG.imap_host, KONFIG.adresse)
ECHT = ("mx.web.de; dkim=pass header.d=web.de header.s=dbd5af2cbaf7; spf=pass smtp.mailfrom=ich@web.de; "
        "dmarc=pass (p=quarantine dis=none) header.from=web.de")
JETZT = datetime(2026, 12, 12, 15, 0)


def befehl(betreff, text="", *, absender=ICH, pruefung=ECHT, datum=JETZT, kennung=None, eigene=False):
    return BefehlsMail(uid="1", nachrichten_id=kennung or f"<{abs(hash((betreff, text, datum)))}@web.de>",
                       absender=absender, betreff=betreff, text=text, datum=datum, pruefung=pruefung,
                       eigene_antwort=eigene)


class Speicher:
    def __init__(self):
        self.ids = set()

    def ist(self, kennung):
        return kennung in self.ids

    def merken(self, kennung):
        self.ids.add(kennung)


def neuer_dienst(tmp_path, jetzt=JETZT):
    speicher = Speicher()
    return ma.MailAuftraege(tmp_path, verarbeitet=speicher.ist, vermerken=speicher.merken, jetzt=lambda: jetzt), speicher


class Jarvis:
    """Attrappe: was die feste Erkennung liefert und welche Werkzeuge tatsächlich liefen."""

    def __init__(self, erkannt=None, uebersicht=None, erfolg=True, fehler=None):
        self.erkannt, self._uebersicht, self.erfolg, self.fehler, self.aufrufe = erkannt, uebersicht, erfolg, fehler, []

    @property
    def ausfuehrer(self):
        return ma.Ausfuehrer(werkzeug=self.werkzeug, erkennen=lambda _t: self.erkannt,
                             uebersicht=lambda _t: self._uebersicht, strukturiert=self.strukturiert)

    def werkzeug(self, name, argumente, anfrage):
        self.aufrufe.append((name, argumente))
        if self.fehler:
            raise self.fehler
        if not self.erfolg:
            return {"success": False, "status": "failed", "error": {"message": "Datenbank gesperrt"}}
        return {"success": True, "status": "success", "result": "Created 1 ToDo(s): Zahnarzt"}

    def strukturiert(self, betreff, text):
        self.aufrufe.append(("strukturiert", betreff))
        return True, "Todo angelegt: „Milch kaufen“."


def ausfuehren(dienst, mail, jarvis, code=""):
    vorgaenge = dienst.vorbereiten([mail], erlaubter_absender=ICH, vertraut=VERTRAUT, code=code)
    assert len(vorgaenge) == 1
    return dienst.bearbeiten(vorgaenge[0], jarvis.ausfuehrer)


# ------------------------------------------------------------------ Echtheit und Befehlscode
def test_echtheit_zaehlt_nur_die_pruefzeile_des_eigenen_anbieters():
    assert ma.echtheit(ECHT, ICH, VERTRAUT) == ma.BESTAETIGT
    assert ma.echtheit("dkim=pass header.d=web.de; dmarc=pass header.from=web.de", ICH, VERTRAUT) == ma.UNBEKANNT
    assert ma.echtheit("mx.boese.example; dmarc=pass header.from=web.de", ICH, VERTRAUT) == ma.UNBEKANNT
    assert ma.echtheit("mx.web.de; dkim=pass header.d=boese.example; dmarc=none", ICH, VERTRAUT) == ma.UNBEKANNT
    assert ma.echtheit("mx.web.de; spf=pass smtp.mailfrom=web.de", ICH, VERTRAUT) == ma.UNBEKANNT   # SPF allein nicht
    assert ma.echtheit("mx.web.de; dkim=none; dmarc=fail (p=reject) header.from=web.de", ICH, VERTRAUT) == ma.GEFAELSCHT
    assert ma.echtheit("", ICH, VERTRAUT) == ma.UNBEKANNT
    google = ma.pruefer("imap.gmail.com", "du@gmail.com")
    assert "google.com" in google and ma.echtheit(
        "mx.google.com; dkim=pass header.i=@gmail.com; dmarc=pass header.from=gmail.com", "du@gmail.com",
        google) == ma.BESTAETIGT


def test_befehlscode():
    code = ma.code_erzeugen()
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", code)
    assert ma.code_entnehmen("Code: abcd-efgh\nErinnere mich", "ABCD-EFGH") == (True, "Erinnere mich")
    assert ma.code_entnehmen("code = ABCDEFGH\nText", "ABCD-EFGH") == (True, "Text")
    assert ma.code_entnehmen("Code: ABCD-EFGX\nText", "ABCD-EFGH") == (False, "Text")       # falscher Code
    assert ma.code_entnehmen("a\nb\nc\nCode: ABCD-EFGH", "ABCD-EFGH")[0] is False             # nur oben gültig
    assert ma.code_entnehmen("Code: ABCD-EFGH", "")[0] is False                                # kein Code eingerichtet


# ------------------------------------------------------------------ Filtern ohne Ausführen
def test_fremdes_altes_doppeltes_und_eigene_antworten_werden_nie_ausgefuehrt(tmp_path):
    dienst, speicher = neuer_dienst(tmp_path)
    gueltig_alt = befehl("[DLive] Notiz: A", datum=JETZT - timedelta(hours=2))
    gueltig_neu = befehl("[DLive] Notiz: B", datum=JETZT - timedelta(hours=1))
    speicher.merken(ma.kennung_von(erledigt := befehl("[DLive] Notiz: schon erledigt")))
    mails = [gueltig_neu, befehl("Re: [DLive] Notiz: B – erledigt", eigene=True), befehl("[DLive] X", eigene=True),
             befehl("[DLive] Todo", absender="boese@example.org"), befehl("Hallo", text="normale Mail"), erledigt,
             zu_alt := befehl("[DLive] Notiz: uralt", datum=JETZT - timedelta(days=8)), gueltig_alt]
    vorgaenge = dienst.vorbereiten(mails, erlaubter_absender=ICH, vertraut=VERTRAUT, code="")
    assert [v.mail.betreff for v in vorgaenge] == ["[DLive] Notiz: A", "[DLive] Notiz: B"]     # älteste zuerst
    assert ma.kennung_von(zu_alt) in speicher.ids                                              # nie mehr ausführen
    assert ma.kennung_von(mails[3]) not in speicher.ids and ma.kennung_von(mails[4]) not in speicher.ids  # still
    viele = [befehl(f"[DLive] Notiz: {i}", datum=JETZT - timedelta(minutes=i)) for i in range(12)]
    assert len(dienst.vorbereiten(viele, erlaubter_absender=ICH, vertraut=VERTRAUT, code="")) == ma.HOECHSTENS_JE_DURCHLAUF


def test_nach_dem_einschalten_nur_neue_auftraege(tmp_path):
    dienst, speicher = neuer_dienst(tmp_path)
    dienst.einschalten()
    assert dienst.automatisch and dienst.aktiv_seit == JETZT and dienst.abruf_seit() == JETZT.date()
    vorher, nachher = befehl("[DLive] Notiz: vorher", datum=JETZT - timedelta(minutes=5)), befehl(
        "[DLive] Notiz: nachher", datum=JETZT + timedelta(minutes=5))
    vorgaenge = dienst.vorbereiten([vorher, nachher], erlaubter_absender=ICH, vertraut=VERTRAUT, code="")
    assert [v.mail.betreff for v in vorgaenge] == ["[DLive] Notiz: nachher"] and ma.kennung_von(vorher) in speicher.ids
    dienst.ausschalten()
    assert not dienst.automatisch


# ------------------------------------------------------------------ Was automatisch laufen darf
def test_automatisch_nur_anlegen_und_uebersichten(tmp_path):
    dienst, _ = neuer_dienst(tmp_path)
    anlegen = Jarvis(erkannt={"kind": "execute", "tool_name": "create_todo",
                              "arguments": {"titel": "Zahnarzt", "datum": "2026-12-13", "uhrzeit": "09:00"}})
    ergebnis = ausfuehren(dienst, befehl("[DLive] Erinnere mich morgen um 9 an den Zahnarzt"), anlegen)
    assert ergebnis.status == ma.ERLEDIGT and anlegen.aufrufe[0][0] == "create_todo"
    assert ergebnis.meldung == "ToDo angelegt: „Zahnarzt“, fällig am 13.12.2026 um 09:00."

    loeschen = Jarvis(erkannt={"kind": "execute", "tool_name": "delete_todo", "arguments": {"todo_id": "Steuer"}})
    ergebnis = ausfuehren(dienst, befehl("[DLive] Lösche das ToDo Steuer"), loeschen)
    assert ergebnis.status == ma.WARTET and loeschen.aufrufe == []                         # nichts gelöscht
    assert [(o.art, o.beschreibung) for o in dienst.offene()] == [("werkzeug", "ToDo löschen („Steuer“)")]

    for werkzeug in ("create_file", "click", "screenshot", "read_file"):
        gefaehrlich = Jarvis(erkannt={"kind": "execute", "tool_name": werkzeug, "arguments": {}})
        assert ausfuehren(dienst, befehl(f"[DLive] {werkzeug}"), gefaehrlich).status == ma.ABGELEHNT
        assert gefaehrlich.aufrufe == []

    rueckfrage = ausfuehren(dienst, befehl("[DLive] Erinnere mich"),
                            Jarvis(erkannt={"kind": "clarification", "prompt": "Woran soll ich dich erinnern?"}))
    assert rueckfrage.status == ma.RUECKFRAGE and "Woran soll ich dich erinnern?" in rueckfrage.meldung

    unklar = ausfuehren(dienst, befehl("[DLive] Jarvis", "Plane meine Woche und verschiebe alles Wichtige"), Jarvis())
    assert unklar.status == ma.NICHT_AUSGEFUEHRT and dienst.offene()[-1].art == "jarvis"
    assert dienst.offene()[-1].text == "Plane meine Woche und verschiebe alles Wichtige"

    frage = Jarvis(uebersicht="Offene ToDos: Zahnarzt (13.12.)")
    ergebnis = ausfuehren(dienst, befehl("[DLive] Was steht heute an?"), frage)
    assert (ergebnis.status, ergebnis.meldung, frage.aufrufe) == (ma.ERLEDIGT, "Offene ToDos: Zahnarzt (13.12.)", [])

    fest = Jarvis()
    assert ausfuehren(dienst, befehl("[DLive] Todo", "Milch kaufen"), fest).status == ma.ERLEDIGT     # wie bisher
    assert fest.aufrufe == [("strukturiert", "[DLive] Todo")]


def test_fehler_ehrlich_und_nie_doppelt(tmp_path):
    dienst, speicher = neuer_dienst(tmp_path)
    erkannt = {"kind": "execute", "tool_name": "create_note", "arguments": {"titel": "Idee", "inhalt": "x"}}
    ergebnis = ausfuehren(dienst, befehl("[DLive] Notiz: Idee"), Jarvis(erkannt=erkannt, erfolg=False))
    assert ergebnis.status == ma.FEHLGESCHLAGEN and "Datenbank gesperrt" in ergebnis.meldung
    absturz = befehl("[DLive] Notiz: Absturz")
    ergebnis = ausfuehren(dienst, absturz, Jarvis(erkannt=erkannt, fehler=OSError("Platte voll")))
    assert ergebnis.status == ma.FEHLGESCHLAGEN and "Platte voll" in ergebnis.meldung
    assert ma.kennung_von(absturz) in speicher.ids                                           # vor dem Ausführen vermerkt
    assert dienst.vorbereiten([absturz], erlaubter_absender=ICH, vertraut=VERTRAUT, code="") == []
    assert [e.status for e in dienst.verlauf()] == [ma.FEHLGESCHLAGEN, ma.FEHLGESCHLAGEN]


def test_unbestaetigter_absender_wartet_und_gefaelschter_wird_abgewiesen(tmp_path):
    dienst, _ = neuer_dienst(tmp_path)
    erkannt = {"kind": "execute", "tool_name": "create_todo", "arguments": {"titel": "Zahnarzt"}}
    jarvis = Jarvis(erkannt=erkannt)
    ergebnis = ausfuehren(dienst, befehl("[DLive] Erinnere mich an den Zahnarzt", pruefung=""), jarvis)
    assert ergebnis.status == ma.WARTET and jarvis.aufrufe == [] and dienst.offene()[0].art == "auftrag"
    nach = dienst.bestaetigen(dienst.offene()[0].id, jarvis.ausfuehrer)                     # du bestätigst in DLive
    assert nach.status == ma.ERLEDIGT and nach.meldung.startswith("Nach deiner Bestätigung: ToDo angelegt")
    assert jarvis.aufrufe and dienst.offene() == []

    mit_code = Jarvis(erkannt=erkannt)
    ergebnis = ausfuehren(dienst, befehl("[DLive] Erinnere mich an X", "Code: ABCD-EFGH", pruefung=""), mit_code,
                          code="ABCD-EFGH")
    assert ergebnis.status == ma.ERLEDIGT and mit_code.aufrufe

    gefaelscht = Jarvis(erkannt=erkannt)
    ergebnis = ausfuehren(dienst, befehl("[DLive] Erinnere mich an Y", "Code: ABCD-EFGH",
                                         pruefung="mx.web.de; dmarc=fail header.from=web.de"), gefaelscht, code="ABCD-EFGH")
    assert ergebnis.status == ma.ABGELEHNT and gefaelscht.aufrufe == []

    ausfuehren(dienst, befehl("[DLive] Erinnere mich an Z", pruefung=""), Jarvis(erkannt=erkannt))
    verworfen = dienst.verwerfen(dienst.offene()[0].id)
    assert verworfen.status == ma.ABGELEHNT and dienst.offene() == []


def test_antwort_nur_an_die_eigene_adresse_mit_schleifenschutz(tmp_path):
    dienst, _ = neuer_dienst(tmp_path)
    mail = befehl("[DLive] Erinnere mich\nBcc: boese@example.org", kennung="<auftrag-1@web.de>")
    ergebnis = ausfuehren(dienst, mail, Jarvis(erkannt={"kind": "execute", "tool_name": "create_todo",
                                                        "arguments": {"titel": "X"}}))
    entwurf = ma.MailAuftraege.antwort(ergebnis, an=ICH)
    assert entwurf.an == ICH and "\n" not in entwurf.betreff and entwurf.betreff.startswith("Re: [DLive]")
    assert entwurf.kopfzeilen == {ANTWORT_KENNUNG: "1"} and entwurf.antwort_auf_id == "<auftrag-1@web.de>"
    smtp = FakeSmtp()
    postfach = Postfach(KONFIG, imap_verbinder=lambda: FakeImap(), smtp_verbinder=lambda: smtp)
    postfach.senden(entwurf)
    gesendet = smtp.gesendet[0]
    assert smtp.empfaenger == [[ICH]] and gesendet[ANTWORT_KENNUNG] == "1"
    assert gesendet["Bcc"] is None and gesendet["Cc"] is None          # Zeilenumbruch im Betreff schleust nichts ein
    assert not ma.betreff_rest(entwurf.betreff)                     # eine Antwort ist nie selbst ein Auftrag


# ------------------------------------------------------------------ Abruf: nur lesend
def test_postfach_findet_auftraege_nur_lesend():
    server = FakeImap()
    gefragt = []
    original = server.uid

    def mitschreiben(befehl_name, *args):
        gefragt.append((befehl_name, args))
        return original(befehl_name, *args)
    server.uid = mitschreiben
    server.hinzufuegen("INBOX", _mail(ICH, "Einkaufsliste", "Milch", "Fri, 11 Dec 2026 09:00:00 +0100"))
    auftrag = _mail(ICH, "[DLive] Erinnere mich morgen an den Zahnarzt", "Code: ABCD-EFGH\nDanke",
                    "Sat, 12 Dec 2026 14:00:00 +0100")
    auftrag = b"Authentication-Results: " + ECHT.encode() + b"\n" + auftrag
    server.hinzufuegen("INBOX", auftrag)
    antwort = _mail(ICH, "[DLive] alt – erledigt", "x", "Sat, 12 Dec 2026 14:01:00 +0100")
    server.hinzufuegen("INBOX", b"X-DLive-Antwort: 1\n" + antwort)
    postfach = Postfach(KONFIG, imap_verbinder=lambda: server, smtp_verbinder=FakeSmtp)
    gefunden = postfach.befehle_abrufen("[DLive]", seit=date(2026, 12, 5))
    assert [m.betreff for m in gefunden] == ["[DLive] Erinnere mich morgen an den Zahnarzt", "[DLive] alt – erledigt"]
    assert gefunden[0].pruefung.startswith("mx.web.de; dkim=pass") and gefunden[0].absender == ICH
    assert "Code: ABCD-EFGH" in gefunden[0].text and not gefunden[0].eigene_antwort and gefunden[1].eigene_antwort
    assert ("SEARCH", (None, "SINCE", "05-Dec-2026")) in gefragt                        # englische Monatsnamen
    assert all(nur_lesen for _b, _o, nur_lesen in server.befehle)                         # nur lesend ausgewählt
    assert all(not e["flags"] for e in server.ordner["INBOX"])                            # nichts als gelesen markiert
    assert all("BODY.PEEK" in str(args) for name, args in gefragt if name == "FETCH")


# ------------------------------------------------------------------ Steuerung und Ansicht
def warte_bis(fenster, bedingung, sekunden=8.0):
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        fenster.update()
        if bedingung():
            return
        time.sleep(0.02)
    raise AssertionError("Zeitüberschreitung")


class Postfachattrappe:
    def __init__(self, mails):
        self.mails, self.gesendet = mails, []

    def befehle_abrufen(self, praefix, seit=None):
        return list(self.mails)

    def senden(self, entwurf):
        self.gesendet.append(entwurf)
        return "Gesendet."


@pytest.mark.gui
def test_steuerung_und_ansicht(tk_fenster, tmp_path):
    from mail.ui import MailAuftragsSteuerung, MailDashboard
    from ui.hintergrund import Hintergrund  # noqa: F401 – dieselbe Hintergrundarbeit wie in DLive
    dienst, _ = neuer_dienst(tmp_path)
    erkannt = {"kind": "execute", "tool_name": "create_todo", "arguments": {"titel": "Zahnarzt"}}
    jarvis = Jarvis(erkannt=erkannt)
    postfach = Postfachattrappe([befehl("[DLive] Erinnere mich an den Zahnarzt")])
    codes = {}
    steuerung = MailAuftragsSteuerung(tk_fenster, dienst, config_laden=lambda: KONFIG, postfach_fabrik=lambda _c: postfach,
                                      ausfuehrer=jarvis.ausfuehrer, code_laden=lambda: codes.get("code", ""),
                                      code_speichern=lambda c: codes.__setitem__("code", c))
    ansicht = MailDashboard(tk_fenster, steuerung)
    ansicht.pruefen_knopf.invoke()                                                      # „Jetzt prüfen“
    warte_bis(tk_fenster, lambda: postfach.gesendet and not steuerung.beschaeftigt)
    assert jarvis.aufrufe and [e.status for e in dienst.verlauf()] == [ma.ERLEDIGT]
    assert postfach.gesendet[0].an == ICH and dienst.verlauf()[0].antwort == "Antwort gesendet"
    assert "1 neuer Auftrag" in steuerung.zustand

    postfach.mails = [befehl("[DLive] Lösche das ToDo Zahnarzt", kennung="<loeschen@web.de>")]
    jarvis.erkannt = {"kind": "execute", "tool_name": "delete_todo", "arguments": {"todo_id": "Zahnarzt"}}
    steuerung.jetzt_pruefen()
    warte_bis(tk_fenster, lambda: dienst.offene() and not steuerung.beschaeftigt)
    assert len(jarvis.aufrufe) == 1                                                       # nichts gelöscht
    tk_fenster.update()
    knopf = next(k for k in _knoepfe(ansicht.offen_liste) if k.cget("text") == "Ausführen")
    knopf.invoke()                                                                        # du bestätigst
    warte_bis(tk_fenster, lambda: len(postfach.gesendet) == 3 and not steuerung.beschaeftigt)
    assert jarvis.aufrufe[-1][0] == "delete_todo" and dienst.offene() == []

    ansicht.schalter_wert.set(True)
    ansicht._schalter()                                                                   # Automatik an
    assert dienst.automatisch and steuerung.geplant and re.fullmatch(r"\w{4}-\w{4}", codes["code"])
    ansicht.schalter_wert.set(False)
    ansicht._schalter()
    assert not dienst.automatisch and not steuerung.geplant
    ansicht.destroy()
    steuerung.jetzt_pruefen()                                                             # Ansicht weg – kein Fehler
    warte_bis(tk_fenster, lambda: not steuerung.beschaeftigt)


def _knoepfe(widget):
    import customtkinter as ctk
    for kind in widget.winfo_children():
        if isinstance(kind, ctk.CTkButton):
            yield kind
        yield from _knoepfe(kind)
