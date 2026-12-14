"""E41 – Nutzungsbedingungen/Datenschutz (Bestätigung, Versionen, Nachweis), Ersteinrichtung, Demo-Modus, Hilfe."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from src.application.services import demo
from src.application.services import zustimmung as zs
from src.application.services.ersteinrichtung import Ersteinrichtung, vorhandene_nutzung


# --------------------------------------------------------------------------- Rechtstexte und Bestätigung
def test_rechtstexte_versioniert_und_als_entwurf_gekennzeichnet():
    dokumente = zs.dokumente()
    assert [d.id for d in dokumente] == ["nutzungsbedingungen", "datenschutz"]
    for dokument in dokumente:
        text = dokument.text
        assert "ENTWURF – rechtlich zu prüfen" in text and dokument.version in text
        assert "16 Jahre" in text                                         # Minderjährige ausdrücklich angesprochen
        assert "@" not in text                                            # keine erfundene Adresse
        assert len(dokument.sha256) == 64


def test_bestaetigung_protokoll_nur_anhaengend(tmp_path):
    protokoll = zs.ZustimmungsProtokoll(tmp_path)
    dokumente = zs.dokumente()
    assert protokoll.fehlende(dokumente) == dokumente
    neu = protokoll.bestaetigen(dokumente, konto="lokal")
    assert {e["art"] for e in neu} == {"akzeptiert", "zur Kenntnis genommen"}
    assert all(e["zeit"] and e["version"] and len(e["sha256"]) == 64 and e["konto"] == "lokal" for e in neu)
    assert protokoll.fehlende(dokumente) == []
    vorher = protokoll.datei.read_text(encoding="utf-8")
    protokoll.bestaetigen(dokumente[:1], konto="lokal")
    nachher = protokoll.datei.read_text(encoding="utf-8")
    assert nachher.startswith(vorher) and len(nachher.splitlines()) == 3   # nie überschrieben, nur angehängt
    assert set(json.loads(nachher.splitlines()[0])) == {"zeit", "dokument", "titel", "version", "sha256", "art",
                                                        "konto", "dlife_version"}        # keine weiteren Daten


def test_neue_version_verlangt_erneute_bestaetigung(tmp_path):
    basis = tmp_path / "rechtliches"
    shutil.copytree(zs.ordner(), basis)
    protokoll = zs.ZustimmungsProtokoll(tmp_path / "Daten")
    protokoll.bestaetigen(zs.dokumente(basis))
    daten = json.loads((basis / "rechtliches.json").read_text(encoding="utf-8"))
    daten["dokumente"][1]["version"] = "1.1"
    (basis / "rechtliches.json").write_text(json.dumps(daten), encoding="utf-8")
    assert [d.id for d in protokoll.fehlende(zs.dokumente(basis))] == ["datenschutz"]


def test_nachweis_export_und_support_mail(tmp_path):
    protokoll = zs.ZustimmungsProtokoll(tmp_path)
    assert "noch keine Bestätigung" in protokoll.nachweis_text()
    protokoll.bestaetigen(zs.dokumente(), konto="Erika")
    datei = protokoll.exportieren(tmp_path / "export" / "nachweis.txt")
    inhalt = datei.read_text(encoding="utf-8")
    assert "keine qualifizierte elektronische Signatur" in inhalt and "Prüfsumme (SHA-256)" in inhalt
    assert json.loads(inhalt.split("--- Protokoll (JSON, alle Bestätigungen) ---\n", 1)[1])[0]["konto"] == "Erika"
    betreff, text = protokoll.support_mail()
    assert "Bestätigung" in betreff and "ausdrücklichen Wunsch" in text and "Version" in text


# --------------------------------------------------------------------------- Ersteinrichtung (Stand)
def test_ersteinrichtung_stand(tmp_path):
    stand = Ersteinrichtung(tmp_path)
    assert stand.noetig and stand.automatisch_zeigen and stand.profilname == "" and not stand.einfuehrung_gesehen
    stand.automatisch_gezeigt()
    assert stand.noetig and not stand.automatisch_zeigen                      # „Später“: nicht bei jedem Start
    stand.profilname_setzen("  Mia   Sophie ")
    stand.einfuehrung_gesehen_merken()
    stand.abschliessen(["ki", "mail", "unbekannt"])
    neu = Ersteinrichtung(tmp_path)
    assert not neu.noetig and neu.profilname == "Mia Sophie" and neu.einfuehrung_gesehen
    assert json.loads(neu.datei.read_text(encoding="utf-8"))["uebersprungen"] == ["ki", "mail"]


def test_schon_benutztes_konto_wird_nie_eingerichtet(tmp_path):
    """Korrektur nach dem Praxistest 13.12.: bestehende Daten → keine Einführung, keine Einrichtung."""
    neu = tmp_path / "Neu"
    (neu / "System" / "logs").mkdir(parents=True)                             # legt DLife selbst an
    (neu / "Einstellungen").mkdir()
    assert not vorhandene_nutzung(neu) and not vorhandene_nutzung(tmp_path / "gibt-es-nicht")
    alt = tmp_path / "Alt"
    (alt / "System").mkdir(parents=True)
    (alt / "app_einstellungen.json").write_text("{}", encoding="utf-8")
    assert vorhandene_nutzung(alt)
    stand = Ersteinrichtung(alt)
    stand.als_bestehend_markieren()
    assert not stand.noetig and not stand.automatisch_zeigen and stand.bestehend
    stand.profilname_setzen("Ich")                                            # bleibt markiert
    assert Ersteinrichtung(alt).bestehend and not Ersteinrichtung(alt).automatisch_zeigen


# --------------------------------------------------------------------------- Demo
def _fingerabdruck(ordner: Path) -> dict[str, int]:
    return {str(p.relative_to(ordner)): p.stat().st_size for p in sorted(ordner.rglob("*")) if p.is_file()}


def test_demo_getrennt_vollstaendig_und_zuruecksetzbar(tmp_path, monkeypatch):
    echte = tmp_path / "Daten"
    (echte / "Notizen_Ordner").mkdir(parents=True)
    (echte / "Notizen_Ordner" / "privat.json").write_text("echt", encoding="utf-8")
    monkeypatch.setenv("DLIVE_BASE_DIR", str(echte))
    vorher = _fingerabdruck(echte)
    ordner = demo.vorbereiten(tmp_path / "Demo")
    inhalt = json.loads((ordner / demo.MARKE).read_text(encoding="utf-8"))["inhalt"]
    assert inhalt == {"aufgaben": 5, "notizen": 3, "termine": 4, "hobbys": 3, "lernplaene": 1, "noten": 80,
                      "schulziele": 2, "trainings": 10}
    assert (ordner / "dlive_main.db").exists() and len(list((ordner / "Kalender_Ordner").glob("*.json"))) == 4
    assert Ersteinrichtung(ordner).profilname == demo.PROFILNAME and not Ersteinrichtung(ordner).noetig
    assert _fingerabdruck(echte) == vorher                                    # echte Daten unberührt
    (ordner / "Hobby_Ordner" / "Änderung.json").write_text("{}", encoding="utf-8")
    demo.vorbereiten(ordner, neu=True)                                        # Ausgangszustand wiederherstellen
    assert not (ordner / "Hobby_Ordner" / "Änderung.json").exists() and demo.bereit(ordner)
    assert _fingerabdruck(echte) == vorher


def test_demo_loescht_nie_fremde_oder_echte_ordner(tmp_path, monkeypatch):
    fremd = tmp_path / "Fremd"
    fremd.mkdir()
    (fremd / "wichtig.txt").write_text("x", encoding="utf-8")
    with pytest.raises(demo.DemoFehler, match="kein Demo-Ordner"):
        demo.vorbereiten(fremd, neu=True)
    with pytest.raises(demo.DemoFehler, match="nicht leer"):
        demo.vorbereiten(fremd)
    assert (fremd / "wichtig.txt").exists()
    echte = tmp_path / "Echt"
    echte.mkdir()
    (echte / demo.MARKE).write_text("{}", encoding="utf-8")                  # selbst mit Markierung: nie der echte Ordner
    monkeypatch.setenv("DLIVE_BASE_DIR", str(echte))
    with pytest.raises(demo.DemoFehler, match="echte Datenordner"):
        demo.vorbereiten(echte, neu=True)
    assert echte.exists()


def test_beispieldaten_nur_im_eigenen_prozess(tmp_path, monkeypatch):
    monkeypatch.setenv("DLIVE_DATA_DIR", str(tmp_path / "Echt"))
    with pytest.raises(demo.DemoFehler, match="eigenen Prozess|Demo-Ordner"):
        demo.erzeugen(tmp_path / "Demo")
    assert not (tmp_path / "Demo").exists()


def test_demo_ordner_je_fassung(tmp_path, monkeypatch):
    from src.core import paths
    monkeypatch.delenv(demo.ORDNER_UMGEBUNG, raising=False)
    monkeypatch.setattr(paths, "app_root", lambda: tmp_path / "Programm" / "programm")
    (tmp_path / "Programm" / "programm").mkdir(parents=True)
    assert demo.demo_ordner() == tmp_path / "Programm" / "programm" / "Demo"           # Entwicklung (Git ignoriert)
    (tmp_path / "Programm" / paths.PAKET_MARKE).write_text("{}", encoding="utf-8")
    assert demo.demo_ordner() == tmp_path / "Programm" / "Demo"                         # tragbar: neben „Daten“
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Lokal"))
    (tmp_path / "Programm" / paths.INSTALLATIONS_MARKE).write_text("{}", encoding="utf-8")
    assert demo.demo_ordner() == tmp_path / "Lokal" / "DLife" / "Demo"                  # installiert


# --------------------------------------------------------------------------- Oberfläche
ctk = pytest.importorskip("customtkinter")


@pytest.mark.gui
def test_zustimmungsfenster_verlangt_beide_haken(tk_fenster, tmp_path, monkeypatch):
    from ui import rechtliches
    protokoll = zs.ZustimmungsProtokoll(tmp_path)
    ereignisse: list[str] = []
    fenster = rechtliches.ZustimmungsFenster(tk_fenster, protokoll=protokoll, dokumente=zs.dokumente(), konto="lokal",
                                             bei_bestaetigt=lambda: ereignisse.append("ok"),
                                             bei_abgelehnt=lambda: ereignisse.append("nein"))
    fenster.withdraw()
    tk_fenster.update()
    assert fenster.knopf.cget("state") == "disabled"
    fenster.haken["nutzungsbedingungen"].set(True)
    fenster._pruefen()
    assert fenster.knopf.cget("state") == "disabled"
    fenster.bestaetigen()                                                      # ohne zweites Häkchen: nichts
    assert not protokoll.datei.exists() and ereignisse == []
    fenster.haken["datenschutz"].set(True)
    fenster._pruefen()
    fenster.bestaetigen()
    assert ereignisse == ["ok"] and protokoll.fehlende() == []


@pytest.mark.gui
def test_ablehnen_speichert_nichts(tk_fenster, tmp_path, monkeypatch):
    from ui import rechtliches
    monkeypatch.setattr(rechtliches.messagebox, "askyesno", lambda *a, **k: True)
    protokoll = zs.ZustimmungsProtokoll(tmp_path)
    ereignisse: list[str] = []
    fenster = rechtliches.ZustimmungsFenster(tk_fenster, protokoll=protokoll, dokumente=zs.dokumente(), konto="lokal",
                                             bei_bestaetigt=lambda: ereignisse.append("ok"),
                                             bei_abgelehnt=lambda: ereignisse.append("nein"))
    fenster.withdraw()
    fenster.ablehnen()
    assert ereignisse == ["nein"] and not protokoll.datei.exists()


@pytest.mark.gui
def test_support_versand_nur_auf_ausdruecklichen_wunsch(tk_fenster, tmp_path, monkeypatch):
    from src.application.services import produkt as pr
    from ui import rechtliches
    protokoll = zs.ZustimmungsProtokoll(tmp_path)
    protokoll.bestaetigen(zs.dokumente())
    gesendet: list[tuple] = []
    karte = rechtliches.RechtlichesKarte(tk_fenster, protokoll=protokoll, farbe="#326237", mail_bereit=lambda: True,
                                         mail_senden=lambda *a: gesendet.append(a) or "ok")
    karte.senden(frage=lambda *a: True)                                        # keine E-Mail-Adresse: kein Versand
    assert not gesendet and "nicht eingerichtet" in karte.status.cget("text")
    monkeypatch.setattr(rechtliches, "produkt", lambda: pr.Produkt(support_adresse="hilfe@example.org"))
    karte.senden(frage=lambda *a: False)                                       # Nutzer sagt nein
    assert not gesendet and "Nicht gesendet" in karte.status.cget("text")
    karte.senden(frage=lambda *a: True)
    for _ in range(50):
        tk_fenster.update()
        if gesendet and "Gesendet" in karte.status.cget("text"):
            break
        tk_fenster.after(20)
    an, betreff, text = gesendet[0]
    assert an == "hilfe@example.org" and text == protokoll.support_mail()[1]
    karte.exportieren(str(tmp_path / "nachweis.txt"))
    assert (tmp_path / "nachweis.txt").exists()
    karte.destroy()


def _status(zustaende: dict[str, str]):
    from src.application.services import einrichtung as ein
    return lambda bereich: ein.BereichStatus(bereich, zustaende[bereich], f"kurz {bereich}", "erklärung")


@pytest.mark.gui
def test_einrichtungspruefung_zeigt_nur_fehlendes(tk_fenster, tmp_path):
    from src.application.services import einrichtung as ein
    from ui import ersteinrichtung as eu
    aufrufe: list[str] = []
    aktionen = eu.Aktionen(status=_status({"ki": ein.BEREIT, "schule": ein.NICHT_EINGERICHTET,
                                           "mail": ein.VERBUNDEN}),
                           einrichten={b: (lambda b=b: aufrufe.append(b)) for b in ("ki", "schule", "mail")},
                           profil_gesetzt=lambda n: aufrufe.append(f"profil:{n}"))
    stand = Ersteinrichtung(tmp_path)
    fenster = eu.EinrichtungsCheck(tk_fenster, stand=stand, aktionen=aktionen)
    fenster.withdraw()
    assert fenster.fehlend == ["schule"]                                      # KI und Mail sind bereit
    texte = []
    stapel = [fenster]
    while stapel:
        w = stapel.pop()
        stapel.extend(w.winfo_children())
        try:
            texte.append(str(w.cget("text")))
        except Exception:  # noqa: BLE001 – Widget ohne Text
            pass
    alles = "\n".join(texte)
    assert "Schon bereit: KI (Jarvis), E-Mail" in alles and "Schule (beste.schule)" in alles
    knoepfe = []
    stapel = [fenster]
    while stapel:
        w = stapel.pop()
        stapel.extend(w.winfo_children())
        if isinstance(w, ctk.CTkButton) and w.cget("text") == "Einrichten …":
            knoepfe.append(w)
    assert len(knoepfe) == 1                                                  # nur der fehlende Bereich
    knoepfe[0].invoke()
    assert aufrufe == ["schule"]
    fenster.name_feld.insert(0, "Mia")
    fenster.fertig()
    assert not stand.noetig and stand.profilname == "Mia" and "profil:Mia" in aufrufe


@pytest.mark.gui
def test_einrichtungspruefung_passwortschutz(tk_fenster, tmp_path):
    from src.application.services import einrichtung as ein
    from ui import ersteinrichtung as eu
    angelegt: list[tuple] = []
    aktionen = eu.Aktionen(status=_status({"ki": ein.BEREIT, "schule": ein.VERBUNDEN, "mail": ein.VERBUNDEN}),
                           einrichten={}, besitzerkonto_anlegen=lambda n, p: angelegt.append((n, p)) or (
                               None if len(p) >= 10 else "Passwort zu kurz"))
    stand = Ersteinrichtung(tmp_path)
    fenster = eu.EinrichtungsCheck(tk_fenster, stand=stand, aktionen=aktionen)
    fenster.withdraw()
    assert fenster.fehlend == []
    fenster.schuetzen.set(True)
    fenster._passwort_felder()
    fenster.name_feld.insert(0, "Mia")
    fenster.passwort1.insert(0, "kurz")
    fenster.passwort2.insert(0, "anders")
    fenster.fertig()
    assert stand.noetig and "stimmen nicht überein" in fenster.meldungen[-1]
    fenster.passwort2.delete(0, "end")
    fenster.passwort2.insert(0, "kurz")
    fenster.fertig()
    assert stand.noetig and fenster.meldungen[-1] == "Passwort zu kurz"
    for feld in (fenster.passwort1, fenster.passwort2):
        feld.delete(0, "end")
        feld.insert(0, "lang-genug-123")
    fenster.fertig()
    assert not stand.noetig and angelegt[-1] == ("Mia", "lang-genug-123") and "besitzerkonto" in aktionen.erledigt


# --------------------------------------------------------------------------- Einführungsvideo
def test_einfuehrung_nur_mit_videodatei(tmp_path):
    from src.application.services import einfuehrung as ef
    assert not ef.laden(tmp_path).vorhanden                                   # nichts da: keine Einführung
    (tmp_path / "einfuehrung.json").write_text(json.dumps({
        "titel": "Hallo", "datei": "film.mp4", "dauer": "3:10", "vorschaubild": "../geheim.png",
        "kapitel": [{"zeit": "0:00", "titel": "Start"}, {"zeit": "1:20"}]}), encoding="utf-8")
    einfuehrung = ef.laden(tmp_path)
    assert not einfuehrung.vorhanden and einfuehrung.vorschaubild is None    # kein Pfad außerhalb des Ordners
    (tmp_path / "film.mp4").write_bytes(b"\x00" * 64)
    einfuehrung = ef.laden(tmp_path)
    assert einfuehrung.vorhanden and einfuehrung.dauer == "3:10"
    assert [k.titel for k in einfuehrung.kapitel] == ["Start"]
    assert "nicht enthalten" in ef.abspielen(ef.laden(tmp_path / "leer"))
    ausgeliefert = ef.laden()
    assert ausgeliefert.titel and ausgeliefert.datei.name == "DLife_Einfuehrung.mp4"


@pytest.mark.gui
def test_einfuehrungsfenster_spielt_ab_und_fuehrt_weiter(tk_fenster, tmp_path):
    from src.application.services import einfuehrung as ef
    from ui.einfuehrung import EinfuehrungsFenster
    (tmp_path / "film.mp4").write_bytes(b"\x00" * 64)
    (tmp_path / "einfuehrung.json").write_text(json.dumps({"datei": "film.mp4", "kapitel": [
        {"zeit": "0:00", "titel": "Was ist DLife?"}]}), encoding="utf-8")
    gespielt, weiter = [], []
    fenster = EinfuehrungsFenster(tk_fenster, einfuehrung=ef.laden(tmp_path), weiter=lambda: weiter.append(1),
                                  automatisch_abspielen=True, abspielen=lambda e: gespielt.append(e.datei) and None)
    fenster.withdraw()
    for _ in range(40):
        tk_fenster.update()
        if gespielt:
            break
        tk_fenster.after(25)
    assert gespielt == [tmp_path / "film.mp4"] and fenster.abgespielt == 1   # gleich am Anfang gestartet
    fenster.knopf_abspielen.invoke()
    assert len(gespielt) == 2
    fenster.knopf_weiter.invoke()
    assert weiter == [1] and not fenster.winfo_exists()


@pytest.mark.gui
def test_hilfeseite_zeigt_support_ueber_und_rechtliches(tk_fenster, tmp_path):
    from ui.hilfe import FRAGEN, HilfeSeite

    seite = HilfeSeite(tk_fenster, farbe_hintergrund="#56c15f", farbe_karte="#326237", datenordner=tmp_path,
                       sicherungen=tmp_path / "Backups", konto="lokal", einfuehrung_abspielen=lambda: None,
                       demo_starten=lambda: None, demo_zuruecksetzen=lambda: None, mail_bereit=lambda: False,
                       mail_senden=None)
    texte = []
    stapel = [seite]
    while stapel:
        w = stapel.pop()
        stapel.extend(w.winfo_children())
        try:
            texte.append(str(w.cget("text")))
        except Exception:  # noqa: BLE001 – Widget ohne Text
            pass
    alles = "\n".join(texte)
    for teil in ("Hilfe & Support", "Kontakt", "Über DLife", "Support über GitHub", "Nutzungsbedingungen",
                 "alle Rechte vorbehalten",
                 "Demo ansehen", "Demo zurücksetzen", "Einführungsvideo ansehen", "Protokollordner öffnen",
                 FRAGEN[0][0]):
        assert teil in alles, teil
    seite.destroy()


def test_neues_profil_bleibt_neu_nach_abgebrochenem_erststart(tmp_path):
    """Abnahmetest B1: ein leerer Datenordner wird sofort als neu vermerkt – Ordner eines abgebrochenen ersten Starts
    machen ihn nicht zu einem „schon benutzten“ Konto; ein wirklich benutztes Konto bleibt bestehend."""
    from src.application.services import ersteinrichtung as es
    daten = tmp_path / "Daten"
    daten.mkdir()
    assert es.bestehende_nutzung_ermitteln(daten) is False
    assert es.Ersteinrichtung(daten).neues_profil
    for ordner in ("Hobby_Ordner", "ToDo_Ordner", "System"):
        (daten / ordner).mkdir()
    (daten / "dlive_main.db").write_bytes(b"")
    assert es.bestehende_nutzung_ermitteln(daten) is False
    alt = tmp_path / "Alt"
    (alt / "Hobby_Ordner").mkdir(parents=True)
    assert es.bestehende_nutzung_ermitteln(alt) is True
    assert not es.Ersteinrichtung(alt).neues_profil
