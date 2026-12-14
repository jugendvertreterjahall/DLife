"""Paket E (E34, 11.12.2026) – Passwortmanager.

Logik: Anlegen/Entsperren, kein Klartext in der Datei, falsches Master-Passwort mit wachsender Wartezeit,
Manipulation und Beschädigung erkannt, Änderungen nur nach erfolgreichem Speichern, Sicherungskopie, Master-Passwort
ändern (neuer Schlüssel, keine Kopie mit altem Passwort), Auto-Sperre, Sicherung/Wiederherstellung, Eingabeprüfung,
Generator, keine Geheimnisse in repr/Protokoll, echte Standardwerte (Argon2id 128 MiB).
Oberfläche (verstecktes Testfenster): einrichten, Eintrag anlegen, kopieren mit Löschen der Zwischenablage, erzeugen,
ungespeicherte Änderungen, sperren/entsperren, Auto-Sperre, Auswahl für das Mailkonto.
"""
from __future__ import annotations

import json
import logging
import time
from types import SimpleNamespace

import pytest

from src.infrastructure.security import tresor as tresor_modul
from src.infrastructure.security.tresor import (
    FalschesMasterPasswort,
    Tresor,
    TresorFehler,
    master_pruefen,
    passwort_erzeugen,
    staerke,
)

SCHNELL = {"name": "argon2id", "iterationen": 1, "speicher_kib": 8 * 1024, "spuren": 1}
MASTER = "Mein langer Tresor-Satz 42"
GEHEIM = "Sehr-Geheim-7!x"


class Uhr:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _tresor(ordner, **kwargs):
    return Tresor(ordner, kdf=SCHNELL, **kwargs)


@pytest.fixture
def offen(tmp_path):
    t = _tresor(tmp_path)
    t.anlegen(MASTER)
    t.hinzufuegen("web.de", "ich@example.org", GEHEIM, "https://web.de", "Notiz mit\nzwei Zeilen")
    return t


# ------------------------------------------------------------------ Logik
def test_anlegen_entsperren_und_kein_klartext_in_der_datei(offen, tmp_path):
    roh = (tmp_path / "tresor.json").read_bytes()
    for klartext in (GEHEIM, "ich@example.org", "web.de", "zwei Zeilen", MASTER):
        assert klartext.encode() not in roh
    kopf = json.loads(roh)
    assert (kopf["format"], kopf["version"], kopf["kdf"]["name"]) == ("DLive-Tresor", 1, "argon2id")

    zweiter = _tresor(tmp_path)
    assert zweiter.vorhanden and not zweiter.entsperrt
    with pytest.raises(TresorFehler, match="gesperrt"):
        zweiter.eintraege()
    zweiter.entsperren(MASTER)
    [e] = zweiter.eintraege()
    assert (e.titel, e.benutzer, e.passwort, e.url, e.notiz) == ("web.de", "ich@example.org", GEHEIM, "https://web.de",
                                                                 "Notiz mit\nzwei Zeilen")
    with pytest.raises(TresorFehler, match="schon einen Tresor"):
        zweiter.anlegen("noch ein Master-Passwort")


def test_falsches_master_passwort_mit_wachsender_wartezeit(offen, tmp_path):
    uhr = Uhr()
    t = _tresor(tmp_path, uhr=uhr)
    for _ in range(3):
        with pytest.raises(FalschesMasterPasswort):
            t.entsperren("falsches Passwort!")
    with pytest.raises(TresorFehler, match="warten") as fehler:
        t.entsperren(MASTER)                                       # auch das richtige wartet die Sperrzeit ab
    assert not isinstance(fehler.value, FalschesMasterPasswort)
    uhr.t += 3
    t.entsperren(MASTER)
    assert t.entsperrt and t._fehlversuche == 0


def test_aenderung_gilt_nur_nach_erfolgreichem_speichern(offen, tmp_path, monkeypatch):
    vorher = (tmp_path / "tresor.json").read_bytes()

    def kaputt(*_a, **_k):
        raise OSError("Datenträger voll")
    monkeypatch.setattr(tresor_modul, "_atomar_schreiben", kaputt)
    with pytest.raises(TresorFehler, match="Speichern fehlgeschlagen"):
        offen.hinzufuegen("GMX", "b@example.org", "x")
    with pytest.raises(TresorFehler, match="Speichern fehlgeschlagen"):
        offen.loeschen(offen.eintraege()[0].id)
    assert [e.titel for e in offen.eintraege()] == ["web.de"] and (tmp_path / "tresor.json").read_bytes() == vorher


@pytest.mark.parametrize("manipulation, erwartet", [
    (lambda d: d["kdf"].update(iterationen=2), FalschesMasterPasswort),      # Kopf gehört zu den geprüften Daten
    (lambda d: d["inhalt"].update(daten=d["inhalt"]["daten"][:-8] + "AAAAAAA="), TresorFehler),
    (lambda d: d["kdf"].pop("salz"), TresorFehler),
    (lambda d: d.update(version=99), TresorFehler),
])
def test_manipulation_und_beschaedigung_werden_erkannt(offen, tmp_path, manipulation, erwartet):
    pfad = tmp_path / "tresor.json"
    daten = json.loads(pfad.read_text(encoding="utf-8"))
    manipulation(daten)
    pfad.write_text(json.dumps(daten), encoding="utf-8")
    with pytest.raises(erwartet):
        _tresor(tmp_path).entsperren(MASTER)
    pfad.write_text("{kaputt", encoding="utf-8")
    with pytest.raises(TresorFehler, match="unlesbar"):
        _tresor(tmp_path).entsperren(MASTER)


def test_sicherungskopie_ist_die_vorige_fassung(offen, tmp_path):
    offen.hinzufuegen("GMX", "b@example.org", "zweites")
    kopie = tmp_path / "kopie"
    kopie.mkdir()
    (kopie / "tresor.json").write_bytes((tmp_path / "tresor.json.bak").read_bytes())
    alt = _tresor(kopie)
    alt.entsperren(MASTER)
    assert [e.titel for e in alt.eintraege()] == ["web.de"] and not list(tmp_path.glob("*.tmp"))


def test_master_aendern_mit_neuem_schluessel(offen, tmp_path):
    vorher = json.loads((tmp_path / "tresor.json").read_text(encoding="utf-8"))
    with pytest.raises(FalschesMasterPasswort):
        offen.master_aendern("falsches altes!", "Ganz neuer Satz 2026")
    with pytest.raises(TresorFehler, match="mindestens"):
        offen.master_aendern(MASTER, "kurz")
    assert (tmp_path / "tresor.json").read_bytes() == json.dumps(vorher, indent=1).encode()
    offen.master_aendern(MASTER, "Ganz neuer Satz 2026")
    nachher = json.loads((tmp_path / "tresor.json").read_text(encoding="utf-8"))
    assert nachher["kdf"]["salz"] != vorher["kdf"]["salz"] and nachher["schluessel"] != vorher["schluessel"]
    with pytest.raises(FalschesMasterPasswort):
        _tresor(tmp_path).entsperren(MASTER)
    neu = _tresor(tmp_path)
    neu.entsperren("Ganz neuer Satz 2026")
    assert neu.eintraege()[0].passwort == GEHEIM
    kopie = tmp_path / "bak"
    kopie.mkdir()
    (kopie / "tresor.json").write_bytes((tmp_path / "tresor.json.bak").read_bytes())
    with pytest.raises(FalschesMasterPasswort):                        # keine Fassung mit dem alten Passwort übrig
        _tresor(kopie).entsperren(MASTER)


def test_auto_sperre_nach_untaetigkeit(tmp_path):
    uhr = Uhr()
    t = _tresor(tmp_path, uhr=uhr)
    t.anlegen(MASTER)
    uhr.t += 200
    t.aktiv()
    uhr.t += 200
    assert t.entsperrt                                                # Tätigkeit schiebt die Sperre hinaus
    uhr.t += 301
    assert not t.entsperrt
    with pytest.raises(TresorFehler, match="gesperrt"):
        t.hinzufuegen("x")


def test_sicherung_speichern_und_wiederherstellen(offen, tmp_path):
    sicherung = offen.exportieren(tmp_path / "extern" / "sicherung.json")
    offen.loeschen(offen.eintraege()[0].id)
    assert offen.eintraege() == []
    with pytest.raises(FalschesMasterPasswort):
        offen.importieren(sicherung, "falsches Passwort!")
    assert offen.importieren(sicherung, MASTER) == 1 and offen.eintraege()[0].passwort == GEHEIM
    offen.sperren()
    with pytest.raises(TresorFehler, match="zuerst den aktuellen Tresor entsperren"):
        offen.importieren(sicherung, MASTER)                         # gesperrter Tresor wird nie überschrieben
    neu = _tresor(tmp_path / "neues_geraet")
    assert neu.importieren(sicherung, MASTER) == 1 and neu.entsperrt   # z. B. auf einem neuen Rechner
    with pytest.raises(TresorFehler, match="anderen Speicherort"):
        neu.exportieren(neu.pfad)


def test_eingaben_werden_geprueft(offen):
    with pytest.raises(TresorFehler, match="Titel"):
        offen.hinzufuegen("   ")
    with pytest.raises(TresorFehler, match="Zeilenumbrüche"):
        offen.hinzufuegen("x", benutzer="a\nb")
    with pytest.raises(TresorFehler, match="zu lang"):
        offen.hinzufuegen("x" * 201)
    eintrag = offen.eintraege()[0]
    with pytest.raises(TresorFehler, match="Unbekanntes Feld"):
        offen.aendern(eintrag.id, erstellt="gestern")
    geaendert = offen.aendern(eintrag.id, passwort="neu-123")
    assert geaendert.passwort == "neu-123" and geaendert.erstellt == eintrag.erstellt
    with pytest.raises(TresorFehler, match="nicht mehr"):
        offen.eintrag("gibt-es-nicht")


def test_generator_staerke_und_master_regeln():
    erzeugt = {passwort_erzeugen(20) for _ in range(20)}
    assert len(erzeugt) == 20 and all(len(p) == 20 for p in erzeugt)
    assert all(any(c.isdigit() for c in p) and any(c.isupper() for c in p) and any(not c.isalnum() for c in p)
               for p in erzeugt)
    assert passwort_erzeugen(5) and len(passwort_erzeugen(5)) == 12 and passwort_erzeugen(30, sonderzeichen=False).isalnum()
    assert staerke("kurz").startswith("zu kurz") and staerke(MASTER) == "stark" and staerke("abcdefghijk").startswith("mittel")
    with pytest.raises(TresorFehler, match="mindestens 10"):
        master_pruefen("kurz")
    with pytest.raises(TresorFehler, match="zu einfach"):
        master_pruefen("aaaaaaaaaaaa")


def test_keine_geheimnisse_in_repr_und_protokoll(offen, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    eintrag = offen.eintraege()[0]
    assert GEHEIM not in repr(eintrag) and GEHEIM not in str(eintrag) and "***" in repr(eintrag)
    with pytest.raises(FalschesMasterPasswort) as fehler:
        _tresor(tmp_path).entsperren("falsches Passwort!")
    assert "falsches Passwort!" not in str(fehler.value) and GEHEIM not in caplog.text and MASTER not in caplog.text


def test_echte_standardwerte_argon2id(tmp_path):
    t = Tresor(tmp_path)
    t.anlegen(MASTER)
    kdf = json.loads(t.pfad.read_text(encoding="utf-8"))["kdf"]
    assert (kdf["name"], kdf["speicher_kib"], kdf["iterationen"], kdf["spuren"]) == ("argon2id", 131072, 3, 4)
    t.hinzufuegen("x", passwort="y")
    zweiter = Tresor(tmp_path)
    zweiter.entsperren(MASTER)
    assert zweiter.eintraege()[0].passwort == "y"


# ------------------------------------------------------------------ Oberfläche
def warte_bis(fenster, bedingung, sekunden: float = 10.0, info=lambda: "") -> None:
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        fenster.update()
        if bedingung():
            return
        time.sleep(0.02)
    raise AssertionError(f"Zeitüberschreitung: erwarteter Zustand wurde nicht erreicht. {info()}")


class FalscheZwischenablage:
    """Ersetzt die echte Zwischenablage, damit Tests nichts auf dem Rechner des Nutzers überschreiben."""

    def __init__(self, widget, monkeypatch):
        self.inhalt = ""
        monkeypatch.setattr(widget, "clipboard_clear", lambda: setattr(self, "inhalt", ""))
        monkeypatch.setattr(widget, "clipboard_append", lambda text: setattr(self, "inhalt", self.inhalt + text))
        monkeypatch.setattr(widget, "clipboard_get", lambda: self.inhalt)


@pytest.mark.gui
def test_oberflaeche_einrichten_eintrag_kopieren_sperren(tk_fenster, tmp_path, monkeypatch):
    from ui import passwortmanager as ui_pm
    ansicht = ui_pm.PasswortManagerAnsicht(tk_fenster, tresor=_tresor(tmp_path), farbe_karte="#326237")
    ablage = FalscheZwischenablage(ansicht, monkeypatch)
    ansicht.zwischenablage = ui_pm.Zwischenablage(ansicht, sekunden=1)
    ansicht.master_feld.insert(0, "zu kurz")
    ansicht.wiederholen_feld.insert(0, "zu kurz")
    ansicht.anlegen()
    assert "mindestens 10" in ansicht.fehler.cget("text") and not ansicht.tresor.vorhanden
    ansicht.master_feld.delete(0, "end")
    ansicht.master_feld.insert(0, MASTER)
    ansicht.wiederholen_feld.delete(0, "end")
    ansicht.wiederholen_feld.insert(0, MASTER + "x")
    ansicht.anlegen()
    assert "stimmen nicht" in ansicht.fehler.cget("text")
    ansicht.wiederholen_feld.delete(0, "end")
    ansicht.wiederholen_feld.insert(0, MASTER)
    ansicht.anlegen()
    warte_bis(tk_fenster, lambda: hasattr(ansicht, "felder") and ansicht.tresor.entsperrt)
    assert "angelegt" in ansicht.status.cget("text")

    for name, wert in (("titel", "web.de"), ("benutzer", "ich@example.org"), ("passwort", GEHEIM)):
        ansicht.felder[name].insert(0, wert)
    assert ansicht.felder["passwort"].cget("show") == "•" and ansicht.speichern()
    assert len(ansicht._zeilen) == 1 and "gespeichert" in ansicht.status.cget("text")

    ansicht.passwort_kopieren()
    assert ablage.inhalt == GEHEIM
    warte_bis(tk_fenster, lambda: ablage.inhalt == "", sekunden=4)    # nach Ablauf aus der Zwischenablage gelöscht
    ansicht.passwort_kopieren()
    ablage.inhalt = "etwas anderes vom Nutzer"
    ansicht.zwischenablage.leeren()
    assert ablage.inhalt == "etwas anderes vom Nutzer"                 # Fremdes bleibt unangetastet

    monkeypatch.setattr(ui_pm.messagebox, "askyesno", lambda *a, **k: True)
    ansicht.erzeugen()
    neu = ansicht.felder["passwort"].get()
    assert neu != GEHEIM and len(neu) == 20 and ansicht.felder["passwort"].cget("show") == ""
    assert ansicht.ungespeichert()
    monkeypatch.setattr(ui_pm.messagebox, "askyesno", lambda *a, **k: False)
    ansicht.neuer_eintrag()                                           # „verwerfen?“ → nein: Formular bleibt
    assert ansicht.felder["passwort"].get() == neu and ansicht.speichern()

    ansicht.passwort_kopieren()
    ansicht.sperren()
    assert ablage.inhalt == "" and not ansicht.tresor.entsperrt and "Gesperrt" in ansicht.status.cget("text")
    ansicht.master_feld.insert(0, "falsches Passwort!")
    ansicht.entsperren()
    warte_bis(tk_fenster, lambda: "stimmt nicht" in ansicht.fehler.cget("text"))
    assert ansicht.master_feld.get() == ""
    ansicht.master_feld.insert(0, MASTER)
    ansicht.entsperren()
    warte_bis(tk_fenster, lambda: ansicht._war_entsperrt and len(ansicht._zeilen) == 1)   # Ansicht neu aufgebaut

    ansicht.tresor.auto_sperre = -1
    ansicht._sperre_pruefen()
    assert "Automatisch gesperrt" in ansicht.status.cget("text") and not ansicht.tresor.entsperrt
    ansicht.tresor.auto_sperre = 300
    ansicht.tresor.entsperren(MASTER)                                 # z. B. im Dialog des Mailkontos entsperrt
    ansicht._sperre_pruefen()
    assert ansicht._war_entsperrt and len(ansicht._zeilen) == 1 and "Entsperrt" in ansicht.status.cget("text")
    ansicht.destroy()


@pytest.mark.gui
def test_auswahl_fuer_das_mailkonto(tk_fenster, offen, tmp_path):
    from mail.config import MailConfig, lade_mail_config
    from src.infrastructure.security.secret_store import SecretStore, SitzungsBackend
    from ui import kommunikation
    from ui.passwortmanager import TresorAuswahl

    offen.sperren()
    fenster = {}
    prozessor = SimpleNamespace(config=MailConfig("", ""))
    prozessor.konfiguration_setzen = lambda config: setattr(prozessor, "config", config)
    store = SecretStore(tmp_path, backend=SitzungsBackend())
    ansicht = kommunikation.BefehleAnsicht(
        tk_fenster, processor=prozessor, store=store, farbe_karte="#326237",
        config_laden=lambda: lade_mail_config(store=store, umgebung_erlaubt=False),
        dashboard_fabrik=lambda eltern: type("D", (kommunikation.ctk.CTkFrame,), {"aktualisieren": lambda self: None})(eltern),
        tresor_auswahl=lambda eltern, uebernehmen: fenster.setdefault("w", TresorAuswahl(eltern, offen, uebernehmen)),
    )
    ansicht.einrichtung_oeffnen()
    ansicht._aus_tresor()
    auswahl = fenster["w"]
    auswahl.withdraw()
    assert "gesperrt" in auswahl.status.cget("text") and auswahl.zeilen == {}
    fehler = []
    aufbauen = auswahl._aufbauen

    def mit_protokoll():                         # „Hintergrund“ verwirft Tk-Fehler aus Rückrufen – hier sichtbar machen
        try:
            aufbauen()
        except Exception as exc:
            fehler.append(repr(exc))
            raise
    auswahl._aufbauen = mit_protokoll
    auswahl.master_feld.insert(0, MASTER)
    auswahl.entsperren()
    warte_bis(tk_fenster, lambda: len(auswahl.zeilen) == 1, sekunden=20,
              info=lambda: f"Status: {auswahl.status.cget('text')!r}, Fehler: {fehler}, entsperrt: {offen.entsperrt}")
    auswahl.waehlen(next(iter(auswahl.zeilen)))
    assert not auswahl.winfo_exists()
    assert ansicht._felder["adresse"].get() == "ich@example.org" and ansicht._felder["passwort"].get() == GEHEIM
    assert "web.de" in ansicht.status.cget("text") and prozessor.config.adresse == ""      # erst „Geschützt speichern“
    ansicht.destroy()
