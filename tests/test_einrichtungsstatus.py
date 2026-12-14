"""E41 – Einrichtungsstatus für KI, Schule und Mail sowie die zentrale Support-Adresse (ohne Netz, mit Attrappen)."""
from __future__ import annotations

import imaplib
import json
import socket
from types import SimpleNamespace

import pytest
import requests

from Dashboards.BesteSchule.api_client import BesteSchuleAPIError
from src.application.services import einrichtung as ein
from src.application.services import produkt as pr
from src.infrastructure.ai.ollama_einrichtung import LaufzeitStatus

KONFIG = SimpleNamespace(ist_konfiguriert=True, adresse="test@example.invalid", imap_host="imap.example.invalid")
LEER = SimpleNamespace(ist_konfiguriert=False, adresse="", imap_host="")


# --------------------------------------------------------------------------- KI
@pytest.mark.parametrize("laufzeit, zustand, ampel", [
    (LaufzeitStatus(True, True, "0.40.22", modelle=("llama3.2:3b",)), ein.BEREIT, "ok"),
    (LaufzeitStatus(True, True, "0.40.22"), ein.KEIN_MODELL, "warnung"),
    (LaufzeitStatus(True, False), ein.LAUFZEIT_AUS, "warnung"),
    (LaufzeitStatus(False, False), ein.LAUFZEIT_FEHLT, "neutral"),
])
def test_ki_status(laufzeit, zustand, ampel):
    status = ein.ki_status(laufzeit)
    assert status.zustand == zustand and status.ampel == ampel and status.optional
    assert "Ohne KI funktionieren alle Bereiche" in status.ohne_verbindung


# --------------------------------------------------------------------------- Schule
class _Api:
    fehler: Exception | None = None

    def __init__(self, token):
        if not token:
            raise ValueError("Kein API-Token übergeben.")

    def verbindung_testen(self):
        if _Api.fehler is not None:
            raise _Api.fehler
        return True


def _fehler(nachricht, status=None, ursache=None):
    exc = BesteSchuleAPIError(nachricht, status)
    exc.__cause__ = ursache
    return exc


@pytest.mark.parametrize("fehler, ok, offline, zustand, text", [
    (None, True, False, ein.VERBUNDEN, "bestätigt"),
    (_fehler("Token wurde abgelehnt (401)", 401), False, False, ein.FEHLGESCHLAGEN, "neuen Token"),
    (_fehler("Keine Verbindung zu beste.schule", ursache=requests.exceptions.ConnectionError()), False, True,
     ein.OFFLINE, "Keine Verbindung"),
    (_fehler("beste.schule antwortet nicht", ursache=requests.exceptions.Timeout()), False, True, ein.OFFLINE,
     "antwortet nicht"),
])
def test_schule_testen_und_status(fehler, ok, offline, zustand, text):
    _Api.fehler = fehler
    try:
        pruefung = ein.schule_testen("token", api_klasse=_Api)
    finally:
        _Api.fehler = None
    assert (pruefung.ok, pruefung.offline) == (ok, offline)
    status = ein.schule_status(True, pruefung)
    assert status.zustand == zustand and text in status.kurz + status.erklaerung
    if zustand == ein.FEHLGESCHLAGEN:
        assert "DLife-Support" in status.erklaerung                     # Kontakt, wo er sinnvoll ist
    if zustand == ein.OFFLINE:
        assert "gespeicherten Noten bleiben nutzbar" in status.erklaerung


def test_schule_ohne_token_und_ungeprueft():
    assert ein.schule_status(False, None).zustand == ein.NICHT_EINGERICHTET
    assert "Notenverlauf" in ein.schule_status(False, None).ohne_verbindung
    assert ein.schule_status(True, None).zustand == ein.EINGERICHTET


# --------------------------------------------------------------------------- Mail
class _Imap:
    fehler: Exception | None = None
    aufrufe = 0

    def __init__(self, config):
        self.config = config

    def verbindung_testen(self):
        _Imap.aufrufe += 1
        if _Imap.fehler is not None:
            raise _Imap.fehler


@pytest.mark.parametrize("fehler, ok, offline, zustand, text", [
    (None, True, False, ein.VERBUNDEN, "keine Mail gelesen"),
    (imaplib.IMAP4.error("AUTHENTICATIONFAILED"), False, False, ein.FEHLGESCHLAGEN, "Anwendungspasswort"),
    (socket.gaierror(11001, "getaddrinfo failed"), False, True, ein.OFFLINE, "nicht gefunden"),
    (TimeoutError("timed out"), False, True, ein.OFFLINE, "antwortet nicht"),
    (ConnectionRefusedError(), False, True, ein.OFFLINE, "antwortet nicht"),
])
def test_mail_testen_und_status(fehler, ok, offline, zustand, text):
    _Imap.fehler = fehler
    try:
        pruefung = ein.mail_testen(KONFIG, client_klasse=_Imap)
    finally:
        _Imap.fehler = None
    assert (pruefung.ok, pruefung.offline) == (ok, offline)
    status = ein.mail_status(KONFIG, pruefung)
    assert status.zustand == zustand and text in status.kurz + status.erklaerung


def test_mail_nicht_eingerichtet():
    status = ein.mail_status(LEER, None)
    assert status.zustand == ein.NICHT_EINGERICHTET and "geschützt gespeichert" in status.erklaerung
    assert ein.mail_status(KONFIG, None).zustand == ein.EINGERICHTET


def test_imap_test_liest_keine_mail(monkeypatch):
    """Der echte Test im Mail-Client meldet sich nur an und ab (kein SELECT, kein FETCH)."""
    from mail.client import ImapMailClient
    from mail.config import MailConfig

    befehle: list[str] = []

    class Verbindung:
        def __init__(self, host, port, timeout=None):
            befehle.append(f"verbinden {host}:{port} timeout={timeout}")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, adresse, passwort):
            befehle.append("login")

        def logout(self):
            befehle.append("logout")

        def __getattr__(self, name):
            raise AssertionError(f"Unerwarteter IMAP-Befehl: {name}")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", Verbindung)
    ImapMailClient(MailConfig(adresse="a@example.invalid", passwort="x", imap_host="imap.example.invalid")).verbindung_testen()
    assert befehle == ["verbinden imap.example.invalid:993 timeout=15.0", "login", "logout"]


# --------------------------------------------------------------------------- letzte Prüfungen
def test_pruefungsspeicher_ohne_zugangsdaten(tmp_path):
    speicher = ein.PruefungsSpeicher(tmp_path)
    assert speicher.holen("mail") is None
    speicher.merken("mail", ein.Pruefung.jetzt(False, True, "Server nicht erreichbar"))
    speicher.merken("schule", ein.Pruefung.jetzt(True, False, "ok"))
    neu = ein.PruefungsSpeicher(tmp_path)
    assert neu.holen("mail").offline and neu.holen("schule").ok
    inhalt = (tmp_path / "Einstellungen" / "einrichtung_pruefungen.json").read_text(encoding="utf-8")
    assert set(json.loads(inhalt)["mail"]) == {"ok", "offline", "meldung", "zeit"}       # nichts außer dem Ergebnis
    neu.merken("mail", None)
    assert ein.PruefungsSpeicher(tmp_path).holen("mail") is None


def test_notwendig_und_optional_getrennt():
    assert "optionale" in ein.NOTWENDIG and "funktioniert vollständig ohne" in ein.NOTWENDIG
    for bereich in ("ki", "schule", "mail"):
        assert ein.WOFUER[bereich] and ein.OHNE[bereich] and ein.TITEL[bereich]


# --------------------------------------------------------------------------- Support
def test_support_platzhalter_wird_nie_als_adresse_gezeigt(monkeypatch, tmp_path):
    produkt = pr.Produkt()
    assert not produkt.support_eingerichtet and produkt.mailto() == ""
    assert "noch nicht hinterlegt" in produkt.support_text() and pr.PLATZHALTER not in produkt.support_text()
    echt = pr.Produkt(support_adresse="hilfe@example.org")
    assert echt.support_eingerichtet and "hilfe@example.org" in echt.support_text()
    assert echt.mailto("Problem mit DLife") == "mailto:hilfe@example.org?subject=Problem%20mit%20DLife"
    assert not pr.Produkt(support_adresse="kein-at-zeichen").support_eingerichtet


def test_support_aus_der_zentralen_konfiguration(monkeypatch, tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "produkt.json").write_text(json.dumps({"support_adresse": "team@example.org"}),
                                                       encoding="utf-8")
    monkeypatch.setattr(pr.paths, "app_root", lambda: tmp_path)
    pr.produkt.cache_clear()
    try:
        assert pr.produkt().support_adresse == "team@example.org" and pr.produkt().name == "DLife"
    finally:
        pr.produkt.cache_clear()


def test_ausgelieferte_konfiguration_enthaelt_nur_den_platzhalter():
    daten = json.loads(pr.konfig_datei().read_text(encoding="utf-8"))
    assert daten["support_adresse"] == pr.PLATZHALTER                  # keine erfundene Adresse


def test_kontakt_ueber_github_ohne_oeffentliche_adresse():
    """Entscheidung 13.12.2026: Kontakt über die GitHub-Issues – keine E-Mail-Adresse, kein Platzhalter im Text."""
    url = "https://github.com/jugendvertreterjahall/DLife/issues"
    github = pr.Produkt(support_url=url)
    assert github.kontakt_eingerichtet and not github.support_eingerichtet and github.mailto() == ""
    assert url in github.support_text() and "noch nicht hinterlegt" not in github.support_text()
    assert not pr.Produkt(support_url="http://unsicher.example").kontakt_eingerichtet
    ausgeliefert = pr.produkt()
    assert ausgeliefert.support_url == url and ausgeliefert.rechteinhaber
