"""Paket D (E34, 11.12.2026) – Postfach-Client für das eigene IMAP-/SMTP-Konto.

Geprüft gegen einen nachgebauten IMAP-Server und SMTP-Postausgang im Speicher (kein Netz, keine echten Konten):
Ordner mit Rollen, Liste ohne Gelesen-Änderung, FLAGS auch nach dem Literal, Lesen mit (verschachtelten) Anhängen,
Anhang speichern ohne Überschreiben, gelesen/markiert, archivieren (auch mit neu angelegtem Archiv) und löschen (mit
und ohne MOVE), Senden/Antworten/Weiterleiten mit Bcc, Fehlertexte ohne Zugangsdaten – und die Oberfläche (Reiter
„Postfach“, Verfassen-Fenster) mit denselben Attrappen.
"""
from __future__ import annotations

import imaplib
import re
import time
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart

import pytest

from mail.config import MailConfig
from mail.postfach import (
    Entwurf,
    Postfach,
    PostfachFehler,
    betreff_mit,
    sicherer_dateiname,
    smtp_server,
    utf7_dekodieren,
)

GEHEIM = "Sehr-Geheimes-Passwort-123"
KONFIG = MailConfig(adresse="ich@example.org", passwort=GEHEIM, imap_host="imap.web.de")


def _mail(von, betreff, text, datum, *, an="ich@example.org", cc="", html=None, anhang=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Date"] = von, an, betreff, datum
    m["Message-ID"] = f"<{abs(hash((von, betreff)))}@example.org>"
    if cc:
        m["Cc"] = cc
    if html is not None:
        m.set_content(html, subtype="html")
    else:
        m.set_content(text)
    if anhang:
        m.add_attachment(anhang[1], maintype="application", subtype="pdf", filename=anhang[0])
    return m.as_bytes()


_ROLLEN = {"Gesendet": "\\Sent", "Entw&APw-rfe": "\\Drafts", "Papierkorb": "\\Trash"}


class FakeImap:
    """Kleiner IMAP-Server im Speicher – genau die Befehle, die das Postfach nutzt."""

    def __init__(self, *, move=True, mit_papierkorb=True, mit_archiv=True, flags_nach_literal=False, weitere=()):
        self.capabilities = ("IMAP4REV1", "UIDPLUS") + (("MOVE",) if move else ())
        self.ordner = {"INBOX": [], "Gesendet": [], "Entw&APw-rfe": []}
        for name, an in (("Archiv", mit_archiv), ("Papierkorb", mit_papierkorb)):
            if an:
                self.ordner[name] = []
        for name in weitere:
            self.ordner[name] = []
        self.flags_nach_literal, self.ablage_scheitert = flags_nach_literal, False
        self.gewaehlt, self.nur_lesen, self.befehle, self.angelegt, self._naechste = None, True, [], [], 100

    def hinzufuegen(self, ordner, roh, flags=()):
        self._naechste += 1
        self.ordner[ordner].append({"uid": self._naechste, "flags": set(flags), "roh": roh})
        return str(self._naechste)

    def list(self):
        zeilen = []
        for name in self.ordner:
            kennzeichen = " ".join(["\\HasNoChildren", *([_ROLLEN[name]] if name in _ROLLEN else [])])
            zeilen.append(f'({kennzeichen}) "/" "{name}"'.encode())
        return "OK", zeilen

    def select(self, name, readonly=False):
        name = name.strip('"')
        if name not in self.ordner:
            return "NO", [b"Mailbox does not exist"]
        self.gewaehlt, self.nur_lesen = name, readonly
        return "OK", [str(len(self.ordner[name])).encode()]

    def create(self, name):
        self.ordner[name.strip('"')] = []
        self.angelegt.append(name.strip('"'))
        return "OK", [b"CREATE completed"]

    def subscribe(self, name):
        return "OK", [b""]

    def _eintraege(self, uids):
        menge = {int(u) for u in str(uids).split(",")}
        return [e for e in self.ordner[self.gewaehlt] if e["uid"] in menge]

    def uid(self, befehl, *args):
        self.befehle.append((befehl, self.gewaehlt, self.nur_lesen))
        if befehl == "SEARCH":
            return "OK", [" ".join(str(e["uid"]) for e in self.ordner[self.gewaehlt]).encode()]
        if befehl == "FETCH":
            antwort = []
            for e in self._eintraege(args[0]):
                flags = f'FLAGS ({" ".join(sorted(e["flags"]))})'
                inhalt = e["roh"].split(b"\n\n", 1)[0] + b"\n\n" if "HEADER.FIELDS" in args[1] else e["roh"]
                vorne = f'1 (UID {e["uid"]} RFC822.SIZE {len(e["roh"])}' + ("" if self.flags_nach_literal else f" {flags}")
                antwort += [(f"{vorne} BODY[] {{{len(inhalt)}}}".encode(), inhalt),
                            f' {flags})'.encode() if self.flags_nach_literal else b")"]
            return "OK", antwort
        if self.nur_lesen:
            return "NO", [b"read-only"]
        if befehl == "STORE":
            for e in self._eintraege(args[0]):
                kennzeichen = set(re.findall(r"\\\w+", args[2]))
                e["flags"] = e["flags"] | kennzeichen if args[1].startswith("+") else e["flags"] - kennzeichen
            return "OK", [b""]
        if befehl in ("MOVE", "COPY"):
            ziel = args[1].strip('"')
            for e in self._eintraege(args[0]):
                self.hinzufuegen(ziel, e["roh"], e["flags"] - {"\\Deleted"})
                if befehl == "MOVE":
                    self.ordner[self.gewaehlt].remove(e)
            return "OK", [b""]
        if befehl == "EXPUNGE":
            return self.expunge()
        raise AssertionError(befehl)

    def expunge(self):
        self.ordner[self.gewaehlt] = [e for e in self.ordner[self.gewaehlt] if "\\Deleted" not in e["flags"]]
        return "OK", [b""]

    def append(self, name, flags, datum, roh):
        if self.ablage_scheitert:
            return "NO", [b"Quota exceeded"]
        self.hinzufuegen(name.strip('"'), roh, {"\\Seen"})
        return "OK", [b""]

    def logout(self):
        return "BYE", [b""]


class FakeSmtp:
    def __init__(self):
        self.gesendet, self.empfaenger = [], []

    def send_message(self, mail, to_addrs=None):
        self.gesendet.append(mail)
        self.empfaenger.append(list(to_addrs or []))
        return {}

    def quit(self):
        pass


@pytest.fixture
def server():
    s = FakeImap()
    s.hinzufuegen("INBOX", _mail("Anna Beispiel <anna@example.org>", "Hausaufgaben", "Bis Freitag bitte Seite 12.",
                                 "Mon, 07 Dec 2026 09:00:00 +0100", cc="bernd@example.org, ich@example.org"), {"\\Seen"})
    s.hinzufuegen("INBOX", _mail("schule@example.org", "=?utf-8?q?Gr=C3=BC=C3=9Fe_vom_Sekretariat?=", "",
                                 "Tue, 08 Dec 2026 10:00:00 +0100", html="<p>Elternabend<br>am <b>Mittwoch</b></p>",
                                 anhang=("Einladung.pdf", b"%PDF-1.4 Einladung")))
    return s


@pytest.fixture
def smtp():
    return FakeSmtp()


@pytest.fixture
def postfach(server, smtp):
    return Postfach(KONFIG, imap_verbinder=lambda: server, smtp_verbinder=lambda: smtp)


# ------------------------------------------------------------------ Lesen
def test_ordner_mit_rollen_und_deutschen_namen():
    p = Postfach(KONFIG, imap_verbinder=lambda: FakeImap(weitere=("INBOX/Projekte", "Sent")))
    assert [(o.anzeige, o.rolle) for o in p.ordner()] == [
        ("Posteingang", "inbox"), ("Entwürfe", "drafts"), ("Gesendet", "sent"), ("Archiv", "archive"),
        ("Papierkorb", "trash"), ("Posteingang › Projekte", ""), ("Sent", "")]   # „Gesendet“ (\Sent) schlägt den Namen
    assert utf7_dekodieren("Entw&APw-rfe") == "Entwürfe" and utf7_dekodieren("A&-B") == "A&B"


def test_abruf_neueste_zuerst_ohne_gelesen_aenderung(postfach, server):
    abruf = postfach.abrufen("INBOX", anzahl=1)
    assert abruf.gesamt == 2 and [k.betreff for k in abruf.koepfe] == ["Grüße vom Sekretariat"]
    koepfe = postfach.nachrichten("INBOX")
    assert [(k.betreff, k.gelesen, k.anhang_vermutet) for k in koepfe] == [
        ("Grüße vom Sekretariat", False, True), ("Hausaufgaben", True, False)]
    assert koepfe[1].absender == "Anna Beispiel <anna@example.org>" and koepfe[1].absender_kurz == "Anna Beispiel"
    assert all(nur_lesen for _, _, nur_lesen in server.befehle)                        # nur lesend geöffnet
    assert "\\Seen" not in server.ordner["INBOX"][1]["flags"]


def test_flags_nach_dem_literal_werden_erkannt(server):
    server.flags_nach_literal = True
    koepfe = Postfach(KONFIG, imap_verbinder=lambda: server).nachrichten("INBOX")
    assert [k.gelesen for k in koepfe] == [False, True]


def test_lesen_html_als_text_und_anhang_speichern_ohne_ueberschreiben(postfach, tmp_path):
    kopf = postfach.nachrichten("INBOX")[0]
    nachricht = postfach.nachricht("INBOX", kopf.uid)
    assert nachricht.text == "Elternabend\nam Mittwoch"
    assert [(a.name, a.typ, a.groesse) for a in nachricht.anhaenge] == [("Einladung.pdf", "application/pdf", 18)]
    erster = postfach.anhang_speichern("INBOX", kopf.uid, 0, tmp_path)
    zweiter = postfach.anhang_speichern("INBOX", kopf.uid, 0, tmp_path)
    assert (erster.name, zweiter.name) == ("Einladung.pdf", "Einladung (2).pdf")
    assert erster.read_bytes() == b"%PDF-1.4 Einladung"


def test_verschachtelte_anhaenge_und_angehaengte_nachricht(tmp_path):
    alt = EmailMessage()
    alt["From"], alt["Subject"] = "oma@example.org", "Alte Nachricht"
    alt.set_content("Weißt du noch?")
    innen = EmailMessage()
    innen.set_content("Hallo, siehe Anhang.")
    innen.add_attachment(b"%PDF plan", maintype="application", subtype="pdf", filename="Plan.pdf")
    innen.add_attachment(alt)
    signiert = MIMEMultipart("signed", protocol="application/pkcs7-signature")
    signiert.attach(innen)
    signatur = MIMEApplication(b"SIGNATUR", "pkcs7-signature")
    signatur.add_header("Content-Disposition", "attachment", filename="smime.p7s")
    signiert.attach(signatur)
    signiert["From"], signiert["Subject"] = "lehrer@example.org", "Signiert"
    server = FakeImap()
    uid = server.hinzufuegen("INBOX", signiert.as_bytes())
    p = Postfach(KONFIG, imap_verbinder=lambda: server)
    nachricht = p.nachricht("INBOX", uid)
    assert nachricht.text == "Hallo, siehe Anhang."
    assert [a.name for a in nachricht.anhaenge] == ["Plan.pdf", "Alte Nachricht.eml", "smime.p7s"]
    gespeichert = p.anhang_speichern("INBOX", uid, 1, tmp_path)
    assert gespeichert.name == "Alte Nachricht.eml" and b"Subject: Alte Nachricht" in gespeichert.read_bytes()


def test_oeffnen_als_gelesen_und_markieren(postfach, server):
    kopf = postfach.nachrichten("INBOX")[0]
    assert postfach.nachricht("INBOX", kopf.uid, als_gelesen=True).kopf.gelesen
    assert "\\Seen" in server.ordner["INBOX"][1]["flags"]
    postfach.gelesen_setzen("INBOX", kopf.uid, False)
    postfach.markieren("INBOX", kopf.uid, True)
    neu = postfach.nachrichten("INBOX")[0]
    assert (neu.gelesen, neu.markiert) == (False, True)


# ------------------------------------------------------------------ Aufräumen
@pytest.mark.parametrize("move", [True, False])
def test_archivieren_und_loeschen_mit_und_ohne_move(server, move):
    server.capabilities = ("IMAP4REV1", "UIDPLUS") + (("MOVE",) if move else ())
    p = Postfach(KONFIG, imap_verbinder=lambda: server)
    erste, zweite = (k.uid for k in p.nachrichten("INBOX"))
    assert p.archivieren("INBOX", erste) == "Archiv"
    assert p.loeschen("INBOX", zweite) == "papierkorb"
    assert server.ordner["INBOX"] == [] and len(server.ordner["Archiv"]) == len(server.ordner["Papierkorb"]) == 1
    im_korb = p.nachrichten("Papierkorb")[0].uid
    assert p.loeschen("Papierkorb", im_korb) == "endgueltig" and server.ordner["Papierkorb"] == []


def test_archiv_wird_auf_wunsch_angelegt():
    server = FakeImap(mit_archiv=False)
    uid = server.hinzufuegen("INBOX", _mail("a@example.org", "x", "y", "Mon, 07 Dec 2026 09:00:00 +0100"))
    p = Postfach(KONFIG, imap_verbinder=lambda: server)
    with pytest.raises(PostfachFehler, match="keinen Archivordner"):
        p.archivieren("INBOX", uid)
    assert p.archiv_anlegen().anzeige == "Archiv" and server.angelegt == ["Archiv"]
    assert p.archivieren("INBOX", uid) == "Archiv" and len(server.ordner["Archiv"]) == 1
    assert "Archiv" in [o.anzeige for o in p.bekannte_ordner]


def test_ohne_papierkorb_wird_nichts_endgueltig_geloescht():
    server = FakeImap(mit_papierkorb=False)
    uid = server.hinzufuegen("INBOX", _mail("a@example.org", "x", "y", "Mon, 07 Dec 2026 09:00:00 +0100"))
    with pytest.raises(PostfachFehler, match="keinen Papierkorb"):
        Postfach(KONFIG, imap_verbinder=lambda: server).loeschen("INBOX", uid)
    assert len(server.ordner["INBOX"]) == 1


# ------------------------------------------------------------------ Schreiben
def test_antworten_an_alle_und_senden_mit_kopie_in_gesendet(postfach, server, smtp):
    original = postfach.nachricht("INBOX", postfach.nachrichten("INBOX")[1].uid)
    entwurf = postfach.antwort_entwurf(original, an_alle=True)
    assert entwurf.an == "Anna Beispiel <anna@example.org>" and entwurf.cc == "bernd@example.org"
    assert entwurf.betreff == "Re: Hausaufgaben" and "> Bis Freitag bitte Seite 12." in entwurf.text
    entwurf.text = "Danke, mache ich." + entwurf.text
    assert postfach.senden(entwurf) == "Gesendet."
    gesendet = smtp.gesendet[0]
    assert (gesendet["To"], gesendet["Cc"], gesendet["In-Reply-To"]) == (
        "Anna Beispiel <anna@example.org>", "bernd@example.org", original.nachrichten_id)
    assert len(server.ordner["Gesendet"]) == 1                                         # Kopie abgelegt


def test_name_mit_komma_bleibt_eine_adresse(smtp):
    server = FakeImap()
    uid = server.hinzufuegen("INBOX", _mail('"Beispiel, Anna" <anna@example.org>', "Frage", "Hallo?",
                                            "Mon, 07 Dec 2026 09:00:00 +0100"))
    p = Postfach(KONFIG, imap_verbinder=lambda: server, smtp_verbinder=lambda: smtp)
    entwurf = p.antwort_entwurf(p.nachricht("INBOX", uid))
    assert entwurf.an == '"Beispiel, Anna" <anna@example.org>'
    p.senden(entwurf)
    assert smtp.empfaenger == [["anna@example.org"]]


def test_bcc_nur_im_umschlag_und_in_der_eigenen_kopie(postfach, server, smtp):
    postfach.senden(Entwurf(an="anna@example.org", bcc="geheim@example.org", betreff="Info", text="Hallo"))
    assert smtp.empfaenger == [["anna@example.org", "geheim@example.org"]]
    assert smtp.gesendet[0]["Bcc"] is None and b"geheim@" not in smtp.gesendet[0].as_bytes()
    assert b"Bcc: geheim@example.org" in server.ordner["Gesendet"][0]["roh"]


def test_senden_gilt_auch_wenn_die_ablage_scheitert(postfach, server, smtp):
    server.ablage_scheitert = True
    hinweis = postfach.senden(Entwurf(an="anna@example.org", betreff="Info", text="Hallo"))
    assert len(smtp.gesendet) == 1 and "konnte nicht abgelegt werden" in hinweis


def test_weiterleiten_nimmt_anhaenge_mit(postfach, smtp):
    original = postfach.nachricht("INBOX", postfach.nachrichten("INBOX")[0].uid)
    entwurf = postfach.weiterleiten_entwurf(original)
    entwurf.an = "oma@example.org"
    postfach.senden(entwurf)
    gesendet = smtp.gesendet[0]
    assert gesendet["Subject"] == "Fwd: Grüße vom Sekretariat"
    assert [t.get_filename() for t in gesendet.iter_attachments()] == ["Einladung.pdf"]
    assert "---------- Weitergeleitete Nachricht ----------" in gesendet.get_body().get_content()


@pytest.mark.parametrize("an, betreff, meldung", [
    ("", "Hallo", "mindestens einen Empfänger"),
    ("keine-adresse", "Hallo", "keine gültige E-Mail-Adresse"),
    ("a@example.org\nBcc: b@example.org", "Hallo", "Zeilenumbrüche"),
    ("a@example.org", "Hallo\nBcc: x@example.org", "Zeilenumbrüche"),
])
def test_ungueltige_eingaben_senden_nichts(postfach, smtp, an, betreff, meldung):
    with pytest.raises(PostfachFehler, match=meldung):
        postfach.senden(Entwurf(an=an, betreff=betreff, text="x"))
    assert smtp.gesendet == []


@pytest.mark.parametrize("ausnahme, meldung", [
    (imaplib.IMAP4.error("LOGIN failed"), "Anmeldung beim Mailserver abgelehnt.*POP3/IMAP-Abruf"),
    (OSError("timed out"), "Keine Verbindung zu imap.web.de")])
def test_fehlertexte_deutsch_ohne_zugangsdaten(ausnahme, meldung):
    def verbinder():
        raise ausnahme
    with pytest.raises(PostfachFehler, match=meldung) as fehler:
        Postfach(KONFIG, imap_verbinder=verbinder).ordner()
    assert GEHEIM not in str(fehler.value)


def test_ohne_konto_klare_meldung():
    with pytest.raises(PostfachFehler, match="Kein Mailkonto eingerichtet"):
        Postfach(MailConfig(adresse="", passwort="")).ordner()


def test_hilfen():
    assert smtp_server(KONFIG) == ("smtp.web.de", 587)
    assert smtp_server(MailConfig("a@b.de", "x", imap_host="imap.gmail.com")) == ("smtp.gmail.com", 465)
    assert smtp_server(MailConfig("a@b.de", "x", imap_host="imap.beispiel.de")) == ("smtp.beispiel.de", 587)
    assert betreff_mit("Re", "AW: Re: Hallo") == "Re: Hallo" and betreff_mit("Fwd", "WG: x") == "Fwd: x"
    assert sicherer_dateiname("..\\..\\boese.exe") == "boese.exe" and sicherer_dateiname("CON.txt") == "_CON.txt"
    assert sicherer_dateiname('a:b?.pdf') == "a_b_.pdf" and sicherer_dateiname(" . ") == "Anhang"


# ------------------------------------------------------------------ Oberfläche
def _kopf(uid, betreff, absender, tage, gelesen=True, markiert=False):
    from mail.postfach import Kopf
    return Kopf(uid=uid, ordner="INBOX", betreff=betreff, absender_name=absender, absender_adresse=f"{uid}@example.org",
                an="ich@example.org", datum=datetime(2026, 12, 10, 9, 0, tzinfo=UTC) - timedelta(days=tage),
                gelesen=gelesen, markiert=markiert)


def test_listenlogik_suche_filter_sortierung():
    from ui.postfach import datum_kurz, sortiert_gefiltert
    koepfe = [_kopf("1", "Elternabend am Mittwoch", "Schule", 1, gelesen=False),
              _kopf("2", "Hausaufgaben", "Anna", 3, markiert=True), _kopf("3", "Re: Elternabend", "Bernd", 2)]
    assert [k.uid for k in sortiert_gefiltert(koepfe)] == ["1", "3", "2"]
    assert [k.uid for k in sortiert_gefiltert(koepfe, sortierung="Älteste zuerst")] == ["2", "3", "1"]
    assert [k.uid for k in sortiert_gefiltert(koepfe, sortierung="Absender A–Z")] == ["2", "3", "1"]
    assert [k.uid for k in sortiert_gefiltert(koepfe, suche="elternabend bernd")] == ["3"]
    assert [k.uid for k in sortiert_gefiltert(koepfe, filter_="Ungelesen")] == ["1"]
    assert [k.uid for k in sortiert_gefiltert(koepfe, filter_="Markiert")] == ["2"]
    jetzt = datetime(2026, 12, 11, 12, 0)
    assert datum_kurz(datetime(2026, 12, 11, 8, 5), jetzt) == "08:05"
    assert datum_kurz(datetime(2026, 3, 1, 8, 5), jetzt) == "01.03." and datum_kurz(datetime(2025, 3, 1), jetzt) == "01.03.25"


def warte_bis(fenster, bedingung, sekunden: float = 8.0, ansicht=None) -> None:
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        fenster.update()
        if bedingung():
            return
        time.sleep(0.02)
    zustand = ""
    if ansicht is not None:     # 12.12.: einmal im Gesamtlauf aufgetreten, einzeln nicht – Zustand für die Diagnose
        zustand = (f" – Status: {ansicht.status.cget('text')!r}, beschäftigt: {ansicht._arbeiter.beschaeftigt}, "
                   f"Aufträge offen: {ansicht._arbeiter._offen}, Abholen geplant: {ansicht._arbeiter._abholen_geplant}")
    raise AssertionError("Zeitüberschreitung: erwarteter Zustand wurde nicht erreicht" + zustand)


def _ansicht(tk_fenster, server, smtp, config=KONFIG, **kwargs):
    from ui.postfach import PostfachAnsicht
    return PostfachAnsicht(tk_fenster, config_laden=lambda: config, farbe_karte="#326237",
                           postfach_fabrik=lambda c: Postfach(c, imap_verbinder=lambda: server, smtp_verbinder=lambda: smtp),
                           **kwargs)


@pytest.mark.gui
def test_oberflaeche_abrufen_oeffnen_suchen_speichern_loeschen(tk_fenster, server, smtp, monkeypatch, tmp_path):
    from ui import postfach as ui_postfach
    ansicht = _ansicht(tk_fenster, server, smtp)
    ansicht.beim_zeigen()                                              # erster Besuch → ruft selbst ab
    warte_bis(tk_fenster, lambda: ansicht.schon_abgerufen and not ansicht._arbeiter.beschaeftigt)
    assert ansicht.status.cget("text") == "✓ Posteingang: 2 Nachrichten, 1 ungelesen"
    assert len(ansicht._zeilen) == 2 and ansicht.konto_label.cget("text") == "ich@example.org"

    ungelesen = next(k for k in ansicht._koepfe if not k.gelesen)
    ansicht._zeilen[ungelesen.uid].invoke()
    warte_bis(tk_fenster, lambda: ansicht._offen is not None, ansicht=ansicht)
    assert "Elternabend" in ansicht.text.get("1.0", "end") and "\\Seen" in server.ordner["INBOX"][1]["flags"]
    assert not ansicht._zeilen[ungelesen.uid].cget("text").startswith("●")       # Zeile sofort als gelesen

    monkeypatch.setattr(ui_postfach.filedialog, "askdirectory", lambda **_k: str(tmp_path))
    ansicht.anhang_speichern(0)
    warte_bis(tk_fenster, lambda: (tmp_path / "Einladung.pdf").exists() and not ansicht._arbeiter.beschaeftigt)
    assert "Gespeichert" in ansicht.status.cget("text")

    ansicht.suche.insert(0, "hausauf")
    ansicht._liste_zeichnen()
    assert list(ansicht._zeilen) == [server.ordner["INBOX"][0]["uid"].__str__()]
    ansicht.suche.delete(0, "end")
    ansicht._liste_zeichnen()

    ansicht.loeschen()
    warte_bis(tk_fenster, lambda: ansicht._offen is None and not ansicht._arbeiter.beschaeftigt)
    assert "In den Papierkorb verschoben." in ansicht.status.cget("text") and len(server.ordner["Papierkorb"]) == 1
    assert len(ansicht._zeilen) == 1
    ansicht.destroy()


@pytest.mark.gui
def test_oberflaeche_ohne_konto_zeigt_einrichtung(tk_fenster, server, smtp):
    aufgerufen = []
    ansicht = _ansicht(tk_fenster, server, smtp, config=MailConfig(adresse="", passwort=""),
                       einrichten=lambda: aufgerufen.append(True))
    ansicht.beim_zeigen()
    tk_fenster.update()
    assert ansicht.status.cget("text").startswith("⚠") and "So richtest du" in ansicht.text.get("1.0", "end")
    assert ansicht.neue_mail() is None and server.befehle == []                        # kein Netzwerk ohne Konto
    ansicht._einrichten_klick()
    assert aufgerufen == [True]
    ansicht.destroy()


@pytest.mark.gui
def test_verfassen_fragt_vor_dem_senden_und_behaelt_text_bei_fehler(tk_fenster, server, smtp, monkeypatch):
    from ui import postfach as ui_postfach
    ansicht = _ansicht(tk_fenster, server, smtp)
    fenster = ansicht.neue_mail()
    fenster.withdraw()
    fenster.felder["an"].insert(0, "kein-at-zeichen")
    fenster.felder["betreff"].insert(0, "Hallo")
    fenster.text.insert("1.0", "Wichtiger Text")
    monkeypatch.setattr(ui_postfach.messagebox, "askyesno", lambda *a, **k: False)
    assert fenster.senden() is False and smtp.gesendet == []                         # Rückfrage verneint
    monkeypatch.setattr(ui_postfach.messagebox, "askyesno", lambda *a, **k: True)
    assert fenster.senden() is True
    warte_bis(tk_fenster, lambda: fenster.fehler.cget("text") != "")
    assert "keine gültige E-Mail-Adresse" in fenster.fehler.cget("text") and fenster.winfo_exists()
    assert "Wichtiger Text" in fenster.text.get("1.0", "end") and smtp.gesendet == []

    fenster.felder["an"].delete(0, "end")
    fenster.felder["an"].insert(0, "oma@example.org")
    assert fenster.senden() is True
    warte_bis(tk_fenster, lambda: not fenster.winfo_exists())
    assert smtp.gesendet[0]["To"] == "oma@example.org" and ansicht.status.cget("text") == "✓ Gesendet."

    entwurf = ansicht.neue_mail()
    entwurf.withdraw()
    entwurf.text.insert("1.0", "Noch nicht fertig")
    monkeypatch.setattr(ui_postfach.messagebox, "askyesno", lambda *a, **k: False)
    entwurf.schliessen()                                                              # „Verwerfen?“ → nein
    assert entwurf.winfo_exists()
    monkeypatch.setattr(ui_postfach.messagebox, "askyesno", lambda *a, **k: True)
    entwurf.schliessen()
    assert not entwurf.winfo_exists()
    ansicht.destroy()
