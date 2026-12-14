"""Mandantentrennung an den Rändern: Mail-Zugang, beste.schule-Token, Widgets, KI-Rechte, Systemprüfung."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from src.application import widget_sitzung
from src.application.services import benutzer as b
from src.core import systempruefung
from src.infrastructure.security.secret_store import SecretStore, SitzungsBackend

PW = "Sommer-Regen-42-Blau"


@pytest.fixture
def stamm(tmp_path, monkeypatch):
    monkeypatch.setenv("DLIVE_BASE_DIR", str(tmp_path))
    monkeypatch.setenv("DLIVE_DATA_DIR", str(tmp_path))
    return tmp_path


def _store(pfad: Path) -> SecretStore:
    return SecretStore(pfad, backend=SitzungsBackend())


# --------------------------------------------------------------------------- IMAP-Zugang je Konto
def test_mail_zugang_kommt_zuerst_aus_dem_geschuetzten_speicher(tmp_path, monkeypatch):
    from mail.config import lade_mail_config, loesche_mail_config, speichere_mail_config

    monkeypatch.setenv("DLIVE_MAIL_ADDRESS", "umgebung@example.org")
    monkeypatch.setenv("DLIVE_MAIL_PASSWORD", "aus-der-umgebung")
    store = _store(tmp_path)

    aus_umgebung = lade_mail_config(store=store)
    assert (aus_umgebung.adresse, aus_umgebung.quelle) == ("umgebung@example.org", "umgebung")

    gespeichert = speichere_mail_config(store, " konto@example.org ", "geheim", "imap.example.org", "993")
    assert gespeichert.quelle == "speicher" and gespeichert.erlaubter_absender == "konto@example.org"
    geladen = lade_mail_config(store=store)
    assert (geladen.adresse, geladen.passwort, geladen.imap_host, geladen.imap_port) == ("konto@example.org", "geheim", "imap.example.org", 993)

    loesche_mail_config(store)
    assert lade_mail_config(store=store).quelle == "umgebung"


def test_weitere_konten_erben_nicht_den_mailzugang_aus_env(tmp_path, monkeypatch):
    """Die .env ist installationsweit: Für nicht-primäre Konten darf sie nicht gelten."""
    from mail.config import lade_mail_config

    (tmp_path / ".env").write_text("DLIVE_MAIL_ADDRESS=admin@example.org\nDLIVE_MAIL_PASSWORD=admin-passwort\n", encoding="utf-8")
    monkeypatch.delenv("DLIVE_MAIL_ADDRESS", raising=False)
    monkeypatch.delenv("DLIVE_MAIL_PASSWORD", raising=False)

    fremd = lade_mail_config(basis_pfad=None, store=_store(tmp_path / "b"), umgebung_erlaubt=False)
    assert not fremd.ist_konfiguriert and fremd.quelle == ""
    monkeypatch.setenv("DLIVE_MAIL_ADDRESS", "shell@example.org")
    monkeypatch.setenv("DLIVE_MAIL_PASSWORD", "shell-passwort")
    assert not lade_mail_config(store=_store(tmp_path / "c"), umgebung_erlaubt=False).ist_konfiguriert

    monkeypatch.delenv("DLIVE_MAIL_ADDRESS")
    monkeypatch.delenv("DLIVE_MAIL_PASSWORD")
    primaer = lade_mail_config(basis_pfad=tmp_path, store=_store(tmp_path / "a"))
    assert primaer.adresse == "admin@example.org" and primaer.quelle == "umgebung"


@pytest.mark.parametrize("adresse, passwort, host", [
    ("keine-adresse", "x", "imap.example.org"), ("a b@example.org", "x", "imap.example.org"),
    ("a@example.org", "", "imap.example.org"), ("a@example.org", "x", "http://boese/"), ("a@example.org", "x", " "),
])
def test_ungueltige_mailzugaenge_werden_nicht_gespeichert(tmp_path, adresse, passwort, host):
    from mail.config import SCHLUESSEL_IMAP, speichere_mail_config

    store = _store(tmp_path)
    with pytest.raises(ValueError):
        speichere_mail_config(store, adresse, passwort, host)
    assert store.get(SCHLUESSEL_IMAP) == ""


@pytest.mark.skipif(os.name != "nt", reason="DPAPI gibt es nur unter Windows")
def test_mailpasswort_liegt_nicht_im_klartext_auf_der_platte(tmp_path):
    from mail.config import lade_mail_config, speichere_mail_config

    store = SecretStore(tmp_path)
    speichere_mail_config(store, "konto@example.org", "sehr-geheimes-mailpasswort")
    for datei in tmp_path.rglob("*"):
        if datei.is_file():
            assert b"sehr-geheimes-mailpasswort" not in datei.read_bytes()
    assert lade_mail_config(store=SecretStore(tmp_path)).passwort == "sehr-geheimes-mailpasswort"


def test_kaputter_speichereintrag_fuehrt_nicht_zum_absturz(tmp_path):
    from mail.config import SCHLUESSEL_IMAP, lade_mail_config

    store = _store(tmp_path)
    for kaputt in ("{kein json", "[]", '{"adresse": "a@b.c"}', '{"adresse": "a@b.c", "passwort": "p", "imap_port": "abc"}'):
        store.set(SCHLUESSEL_IMAP, kaputt)
        config = lade_mail_config(store=store, umgebung_erlaubt=False)
        assert config.imap_port == 993
    assert config.ist_konfiguriert                         # letzter Fall: gültig bis auf den Port


# --------------------------------------------------------------------------- beste.schule-Token
def test_klartext_token_wird_uebernommen_und_die_datei_erst_danach_geloescht(stamm, monkeypatch):
    from Dashboards.BesteSchule import config as bs

    ordner = stamm / "BesteSchule_Ordner"
    ordner.mkdir()
    datei = ordner / "beste_schule_zugang.json"
    datei.write_text(json.dumps({"api_token": "Bearer alt-token-123"}), encoding="utf-8")

    # 1) Ohne dauerhaften Speicher bleibt die Datei liegen – sonst wäre der Token nach dem Neustart weg.
    fluechtig = _store(stamm)
    monkeypatch.setattr(bs, "secret_store", lambda pfad: fluechtig)
    assert bs.token_laden(stamm) == "alt-token-123" and datei.exists()
    assert bs.speicher_ist_dauerhaft(stamm) is False

    # 2) Mit dauerhaftem, zurückgelesenem Eintrag wird die Klartextdatei entfernt.
    dauerhaft = _store(stamm)
    dauerhaft._backend.dauerhaft = True
    monkeypatch.setattr(bs, "secret_store", lambda pfad: dauerhaft)
    assert bs.token_laden(stamm) == "alt-token-123" and not datei.exists()
    assert bs.token_laden(stamm) == "alt-token-123"         # jetzt aus dem geschützten Speicher

    bs.token_speichern(stamm, "  Bearer neu-456 ")
    assert bs.token_laden(stamm) == "neu-456" and not datei.exists()
    bs.token_loeschen(stamm)
    assert bs.token_laden(stamm) is None


def test_token_bleibt_erhalten_wenn_das_sichere_speichern_scheitert(stamm, monkeypatch):
    from Dashboards.BesteSchule import config as bs
    from src.infrastructure.security.secret_store import SecretStoreFehler

    ordner = stamm / "BesteSchule_Ordner"
    ordner.mkdir()
    datei = ordner / "beste_schule_zugang.json"
    datei.write_text(json.dumps({"api_token": "wichtig"}), encoding="utf-8")

    class Kaputt:
        dauerhaft = True

        def get(self, key):
            return ""

        def set(self, key, wert):
            raise SecretStoreFehler("Schlüsselbund gesperrt")

    monkeypatch.setattr(bs, "secret_store", lambda pfad: Kaputt())
    assert bs.token_laden(stamm) == "wichtig" and datei.exists()


def test_tokens_verschiedener_konten_sind_getrennt(stamm, monkeypatch):
    from Dashboards.BesteSchule import config as bs

    speicher = {}
    monkeypatch.setattr(bs, "secret_store", lambda pfad: speicher.setdefault(Path(pfad), _store(Path(pfad))))
    a, c = stamm, stamm / "Benutzer" / "u2"
    c.mkdir(parents=True)
    bs.token_speichern(a, "token-konto-a")
    assert bs.token_laden(c) is None
    bs.token_speichern(c, "token-konto-c")
    assert bs.token_laden(a) == "token-konto-a" and bs.token_laden(c) == "token-konto-c"


# --------------------------------------------------------------------------- Desktop-Widgets
def test_widgets_im_einzelnutzerbetrieb_unveraendert(stamm):
    assert widget_sitzung.widget_freigabe({}) == (True, "")
    assert widget_sitzung.widget_noch_gueltig({}) is True


def test_widgets_im_mehrbenutzerbetrieb_an_die_sitzung_gebunden(stamm):
    verwaltung = b.BenutzerVerwaltung()
    admin = verwaltung.ersteinrichtung("Erika", PW)
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    verwaltung.close()
    umgebung_admin = {widget_sitzung.ENV_BENUTZER: admin.id}
    umgebung_lena = {widget_sitzung.ENV_BENUTZER: lena.id}

    erlaubt, grund = widget_sitzung.widget_freigabe({})                  # z. B. Start über eine Desktop-Verknüpfung
    assert erlaubt is False and "anmelden" in grund
    assert widget_sitzung.widget_freigabe(umgebung_admin)[0] is False    # niemand angemeldet

    widget_sitzung.sitzung_markieren(admin.id)
    assert widget_sitzung.widget_freigabe(umgebung_admin) == (True, "")
    assert widget_sitzung.widget_freigabe(umgebung_lena)[0] is False     # anderes Konto ist angemeldet
    assert widget_sitzung.widget_noch_gueltig(umgebung_admin) is True

    widget_sitzung.sitzung_markieren(lena.id)                            # Kontowechsel
    assert widget_sitzung.widget_noch_gueltig(umgebung_admin) is False   # Widget des alten Kontos schließt sich
    assert widget_sitzung.widget_noch_gueltig(umgebung_lena) is True

    widget_sitzung.sitzung_beenden()                                     # Abmelden
    assert widget_sitzung.widget_noch_gueltig(umgebung_lena) is False
    widget_sitzung.sitzung_beenden()                                     # zweimal abmelden ist harmlos


def test_halb_geschriebene_markierung_gilt_nicht_als_abmeldung(stamm):
    widget_sitzung.sitzung_markieren("u1")
    (stamm / "System" / widget_sitzung.MARKER_NAME).write_text("{halb", encoding="utf-8")
    assert widget_sitzung.widget_noch_gueltig({widget_sitzung.ENV_BENUTZER: "u1"}) is True


# --------------------------------------------------------------------------- KI: Cloud-Recht des Kontos
def test_konto_ohne_cloud_recht_bleibt_lokal_auch_bei_cloud_richtlinie(tmp_path):
    from KI_Module.ki_manager import LocalAIManager
    from src.infrastructure.ai import routing
    from src.infrastructure.ai.model_manager import ModelManager
    from src.infrastructure.ai.providers.base import ChatErgebnis, ModellInfo
    from types import SimpleNamespace

    class Cloud:
        lokal, id, bezeichnung = False, "anthropic", "Fake"

        def __init__(self, *a, **k):
            self.aufrufe = 0

        def konfiguriert(self):
            return True

        def modelle(self):
            return [ModellInfo("anthropic", "stark")]

        def chat(self, *a, **k):
            self.aufrufe += 1
            return ChatErgebnis(text="cloud", modell="stark", assistant_message={"role": "assistant", "content": "cloud"})

    class Keys:
        def get_key(self, name):
            return "k"

        def set_key(self, name, wert):
            pass

    jarvis = object.__new__(LocalAIManager)
    jarvis._lock = threading.RLock()
    jarvis.data_dir = tmp_path
    jarvis.client = SimpleNamespace(base_url="x", chat=lambda *a, **k: {"message": {"role": "assistant", "content": "lokal"}})
    lokales_modell = SimpleNamespace(name="llama", family="llama", parameter_count=1)
    jarvis.registry = SimpleNamespace(models=(lokales_modell,), refresh=lambda: (lokales_modell,), get=lambda name: None)
    jarvis.router = SimpleNamespace(route=lambda *a, **k: SimpleNamespace(model=k.get("preferred_model") or "llama"))
    jarvis._model_manager = ModelManager(tmp_path, Keys(), None, provider_fabriken={"openai": Cloud, "anthropic": Cloud})
    jarvis._model_manager.richtlinie_setzen(routing.RoutingRichtlinie(
        modus=routing.MODUS_CLOUD_BEVORZUGT, schnell_modell="anthropic:stark", stark_modell="anthropic:stark"))

    assert jarvis.answer("Hallo").provider == "anthropic"                # mit Recht: Richtlinie greift

    jarvis.cloud_erlaubt = False                                         # Rolle ohne ki.cloud
    antwort = jarvis.answer("Hallo")
    assert antwort.provider == "ollama" and "beschränkt" in antwort.routing[0]
    with pytest.raises(routing.RoutingAbgelehnt):
        jarvis.answer("Hallo", model="anthropic:stark")
    assert jarvis.answer("Hallo", model="llama").provider == "ollama"    # lokale Wahl bleibt möglich
    assert jarvis._model_manager.anbieter_fuer("anthropic").aufrufe == 1


def test_rollen_decken_alle_verwendeten_rechte_ab():
    rechte = {wert for name, wert in vars(b).items() if name.startswith("RECHT_")}
    assert set().union(*(daten["rechte"] for daten in b.ROLLEN.values())) == rechte
    assert b.ROLLEN["admin"]["rechte"] == rechte                         # der Administrator darf alles
    assert set(b.SEITEN_RECHTE.values()) <= rechte
    assert b.RECHT_NUTZER_VERWALTEN not in b.ROLLEN["standard"]["rechte"]


# --------------------------------------------------------------------------- Systemprüfung des Starters
def test_systempruefung_ist_in_dieser_umgebung_startbereit(tmp_path):
    projekt = Path(__file__).resolve().parents[1]
    bericht = systempruefung.pruefen(tmp_path / "Daten", projekt)
    assert bericht.startbereit and bericht.fehlende_pflichtpakete == ()
    text = bericht.als_text()
    assert "[ok]" in text and "Python" in text and "Datenordner" in text and "[FEHLER]" not in text
    assert (tmp_path / "Daten").is_dir() and list((tmp_path / "Daten").iterdir()) == []   # Schreibtest räumt auf


def test_systempruefung_erklaert_fehlende_pakete_und_installiert_nichts(tmp_path, monkeypatch):
    projekt = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(systempruefung, "_modul_vorhanden", lambda name: name not in {"customtkinter", "anthropic", "tkinter"})
    bericht = systempruefung.pruefen(tmp_path, projekt)
    assert not bericht.startbereit and bericht.fehlende_pflichtpakete == ("customtkinter",)
    assert "anthropic" in bericht.fehlende_optionale
    text = bericht.als_text()
    assert "[FEHLER]  Pflichtpakete: fehlen: customtkinter" in text and "nach deiner Zustimmung" in text
    assert "[FEHLER]  Tk (Fenstersystem)" in text and "[Hinweis] Optional: anthropic" in text


def test_systempruefung_meldet_nicht_beschreibbaren_datenordner_und_fehlendes_programm(tmp_path):
    datei = tmp_path / "ist-eine-datei"
    datei.write_text("x", encoding="utf-8")
    bericht = systempruefung.pruefen(datei / "Daten", tmp_path)          # Ordner unter einer Datei: nicht anlegbar
    text = bericht.als_text()
    assert not bericht.startbereit
    assert "nicht beschreibbar" in text and "Programmdateien" in text


def test_starter_installiert_pakete_nur_nach_zustimmung(tmp_path, monkeypatch):
    import launcher

    bericht = systempruefung.Pruefbericht((), ("customtkinter",), ())
    aufrufe = []
    monkeypatch.setattr(launcher.subprocess, "run", lambda befehl, **k: aufrufe.append(befehl) or type("E", (), {"returncode": 0})())
    monkeypatch.setattr(launcher, "_fragen", lambda titel, text: False)
    assert launcher._pakete_installieren(False, bericht) is False and aufrufe == []     # „Nein“ → nichts passiert

    monkeypatch.setattr(launcher, "_fragen", lambda titel, text: True)
    assert launcher._pakete_installieren(False, bericht) is True
    befehl = aufrufe[0]
    assert befehl[1:4] == ["-m", "pip", "install"] and befehl[-1] == "customtkinter"
    assert "--user" not in befehl and "sudo" not in befehl                             # nur die eigene Umgebung
