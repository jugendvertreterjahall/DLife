"""GUI-Tests der neuen Oberflächenteile (im selben Prozess, mit verstecktem Fenster).

Geprüft wird nicht das Aussehen, sondern dass jede Ansicht fehlerfrei entsteht
und ihre Knöpfe die Dienste tatsächlich bedienen. Netzwerk gibt es hier nicht:
Anbieter und Postfächer sind Attrappen oder nicht eingerichtet.
"""
from __future__ import annotations

import time
from datetime import date
from types import SimpleNamespace

import pytest

ctk = pytest.importorskip("customtkinter")


# Ohne grafische Sitzung überspringt conftest.py alle mit "gui" markierten Tests.
pytestmark = pytest.mark.gui

PW = "Sommer-Regen-42-Blau"
FARBE = "#326237"


@pytest.fixture
def fenster(tk_fenster):
    """Das gemeinsame versteckte Hauptfenster (siehe conftest.py)."""
    return tk_fenster


@pytest.fixture
def stamm(tmp_path, monkeypatch):
    monkeypatch.setenv("DLIVE_BASE_DIR", str(tmp_path))
    monkeypatch.setenv("DLIVE_DATA_DIR", str(tmp_path))
    return tmp_path


def warte_bis(fenster, bedingung, sekunden: float = 8.0) -> None:
    """Ereignisschleife laufen lassen, bis ein Hintergrund-Thread sein Ergebnis gemeldet hat."""
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        fenster.update()
        if bedingung():
            return
        time.sleep(0.02)
    raise AssertionError("Zeitüberschreitung: erwarteter Zustand wurde nicht erreicht")


def texte(widget) -> list[str]:
    """Alle sichtbaren Beschriftungen unterhalb eines Widgets."""
    gefunden = []
    for kind in widget.winfo_children():
        try:
            text = kind.cget("text")
            if isinstance(text, str) and text:
                gefunden.append(text)
        except Exception:
            pass
        gefunden.extend(texte(kind))
    return gefunden


# =========================================================================== Designsystem
def test_tabelle_und_statuszeile(fenster):
    from ui import theme

    tabelle = theme.Tabelle(fenster, ["A", "B"])
    tabelle.setze([])
    assert "Noch keine Einträge." in texte(tabelle)
    tabelle.setze([["eins", 2], ["drei", 4]])
    inhalt = texte(tabelle)
    assert {"A", "B", "eins", "2", "drei", "4"} <= set(inhalt) and "Noch keine Einträge." not in inhalt
    tabelle.setze([["neu", 1]])
    assert "eins" not in texte(tabelle)                       # alte Zeilen werden ersetzt, nicht angehängt

    status = theme.StatusZeile(fenster)
    status.zeige("gespeichert", "ok")
    assert status.cget("text") == "✓ gespeichert"
    status.zeige("kaputt", "fehler")
    assert status.cget("text").startswith("✗")


# =========================================================================== Administration
@pytest.fixture
def admin_umgebung(stamm):
    from src.application.services import telemetrie
    from src.application.services.benutzer import BenutzerVerwaltung

    verwaltung = BenutzerVerwaltung()
    zaehler = telemetrie.Nutzungszaehler(heute=lambda: date(2026, 11, 15))
    yield verwaltung, zaehler
    zaehler.close()
    verwaltung.close()


def test_administration_im_mehrbenutzerbetrieb(fenster, admin_umgebung, monkeypatch):
    from ui import admin_zentrum

    verwaltung, zaehler = admin_umgebung
    admin = verwaltung.ersteinrichtung("Erika", PW)
    lena = verwaltung.konto_anlegen(admin, "Lena", PW)
    for _ in range(3):
        zaehler.erfassen(admin.id, "Todo")
    zaehler.erfassen(lena.id, "Jarvis")

    ansicht = admin_zentrum.AdminZentrum(
        fenster, akteur=admin, mehrbenutzer=True, verwaltung=verwaltung, zaehler=zaehler,
        farbe_hintergrund="#56c15f", farbe_karte=FARBE,
        api_status=lambda: [("Ollama (lokal)", False, "nicht erreichbar"), ("Microsoft Graph", True, "ok")],
        konto_einrichten=lambda: None,
    )
    ansicht.aktualisieren()
    fenster.update()
    alles = texte(ansicht)
    assert any("Registrierte Konten: 2" in t and "Aktiv (7 Tage): 2" in t for t in alles)
    assert "Todo" in alles and "Jarvis" in alles and "Erika  (du)" in alles and "Lena" in alles
    assert not any(PW in t or "scrypt" in t for t in alles)              # keine Passwörter/Hashes in der Oberfläche

    # Konto anlegen über das Formular
    ansicht._neu_name.insert(0, "Tim")
    ansicht._neu_passwort.insert(0, PW)
    ansicht._konto_anlegen()
    assert "Tim" in verwaltung.namen() and ansicht._konten_status.cget("text").startswith("✓")
    assert "Tim" in texte(ansicht)

    # Ungültige Eingabe wird als Fehler gezeigt, nichts wird angelegt
    ansicht._neu_name.insert(0, "Max")
    ansicht._neu_passwort.insert(0, "kurz")
    ansicht._konto_anlegen()
    assert "Max" not in verwaltung.namen() and ansicht._konten_status.cget("text").startswith("✗")

    # Der letzte Administrator lässt sich nicht deaktivieren – die Meldung kommt aus dem Dienst
    ansicht._ausfuehren(lambda: verwaltung.aktiv_setzen(admin, admin.id, False), "sollte nicht erscheinen")
    assert ansicht._konten_status.cget("text").startswith("✗") and verwaltung.holen(admin.id).aktiv

    # Löschen mit Daten (Dialoge beantwortet der Test)
    monkeypatch.setattr(admin_zentrum.messagebox, "askyesno", lambda *a, **k: True)
    (lena.datenordner / "notiz.txt").write_text("x", encoding="utf-8")
    ansicht._konto_loeschen(lena)
    assert "Lena" not in verwaltung.namen() and not lena.datenordner.exists()
    assert lena.id not in zaehler.kennzahlen(3).aktive_tage_je_konto

    # Fehlerprotokoll einsehen wird im Audit vermerkt
    ansicht._fehler_laden()
    assert verwaltung.audit_lesen(admin, 1)[0]["aktion"] == "fehlerprotokoll_eingesehen"

    # Schnittstellenprüfung läuft im Hintergrund und füllt die Tabelle
    ansicht._api_pruefen()
    warte_bis(fenster, lambda: "Microsoft Graph" in texte(ansicht._api_tabelle))
    zeilen = texte(ansicht._api_tabelle)
    assert "nicht verfügbar" in zeilen and "erreichbar" in zeilen
    ansicht.destroy()


def test_administration_im_einzelnutzerbetrieb_bietet_kontoeinrichtung(fenster, admin_umgebung):
    from src.application.services.benutzer import LOKALER_NUTZER
    from ui import admin_zentrum

    verwaltung, zaehler = admin_umgebung
    aufrufe = []
    ansicht = admin_zentrum.AdminZentrum(
        fenster, akteur=LOKALER_NUTZER, mehrbenutzer=False, verwaltung=verwaltung, zaehler=zaehler,
        farbe_hintergrund="#56c15f", farbe_karte=FARBE, api_status=lambda: [], konto_einrichten=lambda: aufrufe.append(1),
    )
    ansicht.aktualisieren()
    fenster.update()
    alles = texte(ansicht)
    # E41: ohne Konten keine „Administration“ und keine Administrator-Registrierung – nur „mit Passwort schützen“
    assert ansicht.titel == "System & Diagnose" and "System & Diagnose" in alles and "Administration" not in alles
    assert "DLife mit Passwort schützen …" in alles and any("Besitzerkonto" in t for t in alles)
    assert not any("Administrator und" in t or "Erstes Konto" in t for t in alles)
    knopf = next(k for k in ansicht._konten_rahmen.winfo_children() if getattr(k, "cget", None) and k.cget("text") == "DLife mit Passwort schützen …")
    knopf.invoke()
    assert aufrufe == [1]
    ansicht.destroy()


def test_administration_vergibt_keine_verwaltungsrechte_beim_anlegen(fenster, admin_umgebung, monkeypatch):
    """E41: Beim Anlegen nur Standard/Eingeschränkt; der Besitzer hat keine Rollenauswahl; Mitverwaltung nur mit
    seinem Passwort – eine Mitverwaltung selbst bekommt die Option gar nicht angeboten."""
    from ui import admin_zentrum

    verwaltung, zaehler = admin_umgebung
    besitzer = verwaltung.ersteinrichtung("Erika", PW)
    lena = verwaltung.konto_anlegen(besitzer, "Lena", PW)

    def ansicht_fuer(akteur):
        ansicht = admin_zentrum.AdminZentrum(
            fenster, akteur=akteur, mehrbenutzer=True, verwaltung=verwaltung, zaehler=zaehler,
            farbe_hintergrund="#56c15f", farbe_karte=FARBE, api_status=list, konto_einrichten=lambda: None)
        ansicht.aktualisieren()
        fenster.update()
        return ansicht

    ansicht = ansicht_fuer(besitzer)
    assert ansicht.titel == "Administration"
    assert list(ansicht._neu_rolle.cget("values")) == ["Standardnutzer", "Eingeschränkt (nur lokale KI, keine Kommunikation)"]
    assert "Besitzer" in texte(ansicht)                                        # Besitzer: feste Rolle, kein Menü
    menues = [w for w in ansicht._konten_rahmen.winfo_children() if isinstance(w, ctk.CTkOptionMenu)]
    assert len(menues) == 1 and "Mitverwaltung (alle Rechte)" in menues[0].cget("values")

    # Mitverwaltung vergeben: Rückfrage + Besitzer-Passwort; falsches Passwort ändert nichts
    monkeypatch.setattr(admin_zentrum.messagebox, "askyesno", lambda *a, **k: True)
    eingaben = iter(["falsch-falsch-falsch", PW])

    def dialog(eltern, titel, felder, pruefen, *, knopf="Speichern"):
        for wert in eingaben:
            try:
                pruefen([wert])
                return True
            except ValueError:
                assert verwaltung.holen(lena.id).rolle == "standard"
        return False

    monkeypatch.setattr(admin_zentrum, "passwort_dialog", dialog)
    ansicht._rolle_waehlen(verwaltung.holen(lena.id), "admin")
    assert verwaltung.holen(lena.id).rolle == "admin" and "Verwaltungsrechte" in ansicht._konten_status.cget("text")
    ansicht.destroy()

    lena = verwaltung.holen(lena.id)
    tim = verwaltung.konto_anlegen(lena, "Tim", PW)
    ansicht = ansicht_fuer(lena)                                               # Mitverwaltung sieht keine Beförderung
    werte = [list(w.cget("values")) for w in ansicht._konten_rahmen.winfo_children() if isinstance(w, ctk.CTkOptionMenu)]
    tim_werte = [w for w in werte if "Mitverwaltung (alle Rechte)" not in w]
    assert tim_werte, werte                                                    # Tims Menü ohne Verwaltungsrechte
    assert verwaltung.holen(tim.id).rolle == "standard"
    ansicht.destroy()


# =========================================================================== KI-Einstellungen
class _Keys:
    speicherort, dauerhaft = "Test-Speicher", True

    def __init__(self):
        self.werte = {}

    def get_key(self, name):
        return self.werte.get(name, "")

    def set_key(self, name, wert):
        self.werte[name] = wert


class _Provider:
    lokal = False

    def __init__(self, quelle, *, anbieter_id="anthropic", bezeichnung="Anthropic (Claude)", **_):
        self.id, self.bezeichnung, self._quelle = anbieter_id, bezeichnung, quelle

    def konfiguriert(self):
        return bool(self._quelle())

    def modelle(self):
        from src.infrastructure.ai.providers.base import ModellInfo, ProviderFehler

        if self._quelle() == "falsch":
            raise ProviderFehler("anmeldung", "Schlüssel abgelehnt")
        return [ModellInfo(self.id, "gross"), ModellInfo(self.id, "klein")]


def _ki_ansicht(fenster, tmp_path, **kwargs):
    from src.infrastructure.ai.model_manager import ModelManager
    from src.infrastructure.ai.tool_registry import AktionsProtokoll, Risiko, ToolBerechtigungen, ToolRegistry, ToolSpec
    from ui.ki_einstellungen import KIEinstellungen

    manager = ModelManager(tmp_path, _Keys(), None, provider_fabriken={"openai": _Provider, "anthropic": _Provider})
    register = ToolRegistry(ToolBerechtigungen(tmp_path / "r.json"), AktionsProtokoll(tmp_path / "p.jsonl"))
    register.registrieren(ToolSpec("create_todo", "ToDo anlegen", {}, lambda **a: "ok", Risiko.SCHREIBEN, "todo"))
    register.registrieren(ToolSpec("click", "Klicken", {}, lambda **a: "ok", Risiko.KRITISCH, "desktop"))
    geaendert = []
    ansicht = KIEinstellungen(fenster, laufzeit=SimpleNamespace(model_manager=manager), werkzeug_register=register,
                              farbe_karte=FARBE, bei_katalog_aenderung=lambda: geaendert.append(1), **kwargs)
    return ansicht, manager, register, geaendert


def test_ki_einstellungen_schluessel_verbindung_routing_und_berechtigungen(fenster, tmp_path):
    from src.infrastructure.ai import routing

    ansicht, manager, register, geaendert = _ki_ansicht(fenster, tmp_path)
    fenster.update()
    assert "Schlüsselspeicher: Test-Speicher" in texte(ansicht)

    # Schlüssel speichern: Feld wird geleert, der Wert landet im Schlüsselspeicher, nicht in der Oberfläche
    feld = ansicht._schluessel_felder["anthropic"]
    feld.insert(0, "sk-ant-test-nicht-echt")
    ansicht._schluessel_speichern("anthropic")
    assert manager._keys.werte["Anthropic"] == "sk-ant-test-nicht-echt" and feld.get() == ""
    assert not any("sk-ant-test" in t for t in texte(ansicht))

    # Verbindung prüfen (Hintergrund-Thread) → Modelle stehen danach in den Routing-Menüs
    ansicht._verbindung_pruefen("anthropic")
    warte_bis(fenster, lambda: ansicht._anbieter_status["anthropic"].cget("text").startswith("✓"))
    assert "anthropic:gross" in ansicht._stark.cget("values") and geaendert

    ansicht._modus.set("Lokal bevorzugt")
    ansicht._stark.set("anthropic:gross")
    ansicht._routing_speichern()
    assert manager.richtlinie == routing.RoutingRichtlinie(modus=routing.MODUS_LOKAL_BEVORZUGT, stark_modell="anthropic:gross")

    # Falscher Schlüssel → sichtbarer Fehler statt stiller Erfolg
    manager._keys.werte["OpenAI"] = "falsch"
    ansicht._verbindung_pruefen("openai")
    warte_bis(fenster, lambda: ansicht._anbieter_status["openai"].cget("text").startswith("✗"))
    assert "Schlüssel abgelehnt" in ansicht._anbieter_status["openai"].cget("text")

    # Preis hinterlegen und Verbrauch anzeigen
    manager.verbrauch.erfassen(anbieter="anthropic", modell="gross", eingabe_tokens=1000, ausgabe_tokens=500)
    ansicht.verbrauch_aktualisieren()
    assert "unbekannt" in texte(ansicht._verbrauch_tabelle)             # ohne Preis keine erfundenen Kosten
    ansicht._preis_modell.insert(0, "anthropic:gross")
    ansicht._preis_ein.insert(0, "4")
    ansicht._preis_aus.insert(0, "abc")
    ansicht._preis_speichern()
    assert ansicht._verbrauch_status.cget("text").startswith("✗") and manager.preis("anthropic:gross") is None

    # Berechtigungen: kritisches Werkzeug steht auf „Nachfragen“; Protokoll zeigt Entscheidungen
    assert "Nachfragen" in [m.get() for m in ansicht._rechte_karte.inhalt.winfo_children() if isinstance(m, ctk.CTkOptionMenu)]
    register.ausfuehren("click", {})
    ansicht.protokoll_aktualisieren()
    assert "abgelehnt" in texte(ansicht._protokoll_tabelle)
    ansicht.destroy()


def test_ki_einstellungen_ohne_cloud_recht_zeigen_nur_lokales(fenster, tmp_path):
    ansicht, _, _, _ = _ki_ansicht(fenster, tmp_path, cloud_erlaubt=False)
    fenster.update()
    alles = texte(ansicht)
    assert ansicht._schluessel_felder == {} and not hasattr(ansicht, "_routing_karte")
    assert "Modellwahl" not in alles and "Anthropic (Claude)" not in alles
    assert any("auf lokale Modelle beschränkt" in t for t in alles)
    ansicht._katalog_geaendert()                                        # darf ohne Routing-Karte nicht abstürzen
    ansicht.destroy()


# =========================================================================== Kommunikation
class _Dashboard(ctk.CTkFrame):
    aktualisiert = 0

    def aktualisieren(self):
        self.aktualisiert += 1


def test_imap_zugang_wird_geschuetzt_gespeichert_und_nie_angezeigt(fenster, tmp_path, monkeypatch):
    from mail.config import MailConfig, lade_mail_config
    from src.infrastructure.security.secret_store import SecretStore, SitzungsBackend
    from ui import kommunikation

    store = SecretStore(tmp_path, backend=SitzungsBackend())
    prozessor = SimpleNamespace(config=MailConfig("alt@example.org", "altes-passwort", quelle="umgebung"))
    prozessor.konfiguration_setzen = lambda config: setattr(prozessor, "config", config)
    ansicht = kommunikation.BefehleAnsicht(
        fenster, processor=prozessor, store=store, farbe_karte=FARBE,
        config_laden=lambda: lade_mail_config(store=store, umgebung_erlaubt=False),
        dashboard_fabrik=lambda eltern: _Dashboard(eltern),
    )
    fenster.update()
    assert ".env (Klartext)" in ansicht.status.cget("text")

    ansicht._aus_umgebung_uebernehmen()                                 # ein Klick: aus .env in den geschützten Speicher
    assert prozessor.config.quelle == "speicher" and prozessor.config.passwort == "altes-passwort"
    assert ansicht.dashboard.aktualisiert == 1 and "DLIVE_MAIL_PASSWORD" in ansicht.status.cget("text")

    ansicht._formular_umschalten()
    assert ansicht._felder["adresse"].get() == "alt@example.org" and ansicht._felder["passwort"].get() == ""
    ansicht._felder["adresse"].delete(0, "end")
    ansicht._felder["adresse"].insert(0, "keine-adresse")
    ansicht._speichern()
    assert ansicht.status.cget("text").startswith("✗") and prozessor.config.adresse == "alt@example.org"

    ansicht._felder["adresse"].delete(0, "end")
    ansicht._felder["adresse"].insert(0, "neu@example.org")
    ansicht._felder["passwort"].insert(0, "neues-passwort")
    ansicht._speichern()
    assert prozessor.config.adresse == "neu@example.org" and prozessor.config.passwort == "neues-passwort"
    assert not any("neues-passwort" in t for t in texte(ansicht))

    monkeypatch.setattr(kommunikation.messagebox, "askyesno", lambda *a, **k: True)
    ansicht._entfernen()
    assert not prozessor.config.ist_konfiguriert and "nicht eingerichtet" not in ansicht.status.cget("text")
    ansicht._zustand_zeigen()
    assert "nicht eingerichtet" in ansicht.status.cget("text")
    ansicht.destroy()


def test_kommunikationszentrum_ohne_microsoft_konto(fenster, stamm):
    from src.application.services.microsoft_dienst import MicrosoftDienst
    from src.infrastructure.security.secret_store import SecretStore, SitzungsBackend
    from ui.kommunikation import KommunikationsZentrum

    dienst = MicrosoftDienst(stamm, store=SecretStore(stamm, backend=SitzungsBackend()))
    zentrum = KommunikationsZentrum(
        fenster, dienst=dienst, ki=SimpleNamespace(), farbe_hintergrund="#56c15f", farbe_karte=FARBE,
        todo_anlegen=lambda v: "ok", termin_anlegen=lambda v: "ok", befehle_ansicht=lambda eltern: _Dashboard(eltern),
    )
    fenster.update()
    assert zentrum._reiter.get() == "DLive-Befehle"                     # ohne Outlook bleibt der bisherige Einstieg

    zentrum.zeige("Outlook")
    outlook = zentrum.seite("Outlook")
    assert "Noch nicht mit Microsoft verbunden." in outlook.status.cget("text")
    outlook._client_id.insert(0, "keine-guid")
    outlook._anmelden()                                                 # ungültige Eingabe → Fehlertext, kein Netzwerk
    assert outlook._einrichtung_status.cget("text").startswith("✗")
    outlook.laden()                                                     # nicht angemeldet → bleibt bei der Einrichtung

    zentrum.zeige("Teams")
    teams = zentrum.seite("Teams")
    teams.laden()
    assert teams.status.cget("text").startswith("⚠") and "Outlook" in teams.status.cget("text")
    teams._besprechungen_laden()
    assert teams.status.cget("text").startswith("⚠")
    assert "Nachrichten senden – nicht verfügbar" in teams._text.get("1.0", "end")
    zentrum.destroy()


def test_kommunikationszentrum_mit_postfach(fenster, stamm):
    """E34 Paket D: Reiter „Postfach“ vorn und Start dort, solange Outlook nicht verbunden ist; „Konto …“ führt zum
    Formular der Zugangsdaten; ohne Konto gibt es beim Öffnen keinen Netzwerkzugriff."""
    from mail.config import MailConfig
    from src.application.services.microsoft_dienst import MicrosoftDienst
    from src.infrastructure.security.secret_store import SecretStore, SitzungsBackend
    from ui.kommunikation import KommunikationsZentrum
    from ui.postfach import PostfachAnsicht

    class Befehle(_Dashboard):
        formular_offen = False

        def einrichtung_oeffnen(self):
            self.formular_offen = True

    verbindungen = []
    dienst = MicrosoftDienst(stamm, store=SecretStore(stamm, backend=SitzungsBackend()))
    zentrum = KommunikationsZentrum(
        fenster, dienst=dienst, ki=SimpleNamespace(), farbe_hintergrund="#56c15f", farbe_karte=FARBE,
        todo_anlegen=lambda v: "ok", termin_anlegen=lambda v: "ok", befehle_ansicht=lambda eltern: Befehle(eltern),
        postfach_ansicht=lambda eltern: PostfachAnsicht(
            eltern, config_laden=lambda: MailConfig(adresse="", passwort=""), farbe_karte=FARBE,
            postfach_fabrik=lambda c: verbindungen.append(c)),
    )
    fenster.update()
    assert zentrum._reiter.cget("values")[0] == "Postfach" and zentrum._reiter.get() == "Postfach"
    zentrum.beim_zeigen()
    postfach = zentrum.seite("Postfach")
    assert postfach.status.cget("text").startswith("⚠") and verbindungen == []
    postfach._einrichten_klick()
    assert zentrum._reiter.get() == "DLive-Befehle" and zentrum.seite("DLive-Befehle").formular_offen
    zentrum.destroy()
