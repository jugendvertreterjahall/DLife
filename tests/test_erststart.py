"""E41 – Erster Start der echten Anwendung (eigener Prozess): neuer Nutzer, schon benutztes Konto, Demo-Modus.

Korrektur nach dem Praxistest 13.12.: Ein schon benutztes Konto wird nie eingerichtet. Neue Nutzer sehen (falls
vorhanden) zuerst das Einführungsvideo, dann die Bestätigung, dann eine kurze Prüfung nur dessen, was fehlt.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJEKT = Path(__file__).resolve().parents[1]
TREIBER = PROJEKT / "tests" / "erststart_treiber.py"


def _lauf(extra: dict[str, str]) -> dict:
    umgebung = {k: v for k, v in os.environ.items()
                if k not in {"DLIVE_SESSION_TOKEN", "DLIVE_WIDGET_BENUTZER", "DLIVE_DEMO", "ERSTSTART_VIDEO"}}
    umgebung.update({"DLIVE_MAIL_ADDRESS": "", "DLIVE_MAIL_PASSWORD": "", "OLLAMA_HOST": "http://127.0.0.1:9",
                     "PYTHONIOENCODING": "utf-8", **extra})
    lauf = subprocess.run([sys.executable, str(TREIBER)], cwd=str(PROJEKT), env=umgebung, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=300, check=False)
    zeile = next((z for z in lauf.stdout.splitlines() if z.startswith("ERSTSTART ")), None)
    assert zeile, f"STDOUT:\n{lauf.stdout[-2000:]}\nSTDERR:\n{lauf.stderr[-3000:]}"
    befund = json.loads(zeile.removeprefix("ERSTSTART "))
    assert befund["fehler"] is None, befund["fehler"]
    return befund["ergebnis"]


def _daten(ordner: Path) -> dict[str, str]:
    return {"DLIVE_BASE_DIR": str(ordner), "DLIVE_DATA_DIR": str(ordner)}


@pytest.mark.gui
@pytest.mark.langsam
def test_neuer_nutzer_einfuehrung_bestaetigung_kurze_pruefung(tmp_path):
    video = tmp_path / "Einfuehrung"
    video.mkdir()
    (video / "DLife_Einfuehrung.mp4").write_bytes(b"\x00" * 128)
    (video / "einfuehrung.json").write_text(json.dumps({"datei": "DLife_Einfuehrung.mp4"}), encoding="utf-8")
    e = _lauf({**_daten(tmp_path / "Daten"), "ERSTSTART_VIDEO": str(video)})
    assert e["titel"] == "DLife" and not e["demo_banner"] and not e["bestehende_nutzung"]
    assert e["einfuehrung"] == 1 and e["video_gestartet"] == 1 and e["zustimmung_vor_einfuehrung"] == 0   # Video zuerst
    assert e["zustimmungsfenster"] == 1 and e["check_vor_bestaetigung"] == 0 and e["knopf_vor_haken"] == "disabled"
    assert e["einrichtungscheck"] == 1 and e["fehlend"] == ["ki", "schule", "mail"]   # Ollama hier absichtlich aus
    assert e["protokoll_zeilen"] == 2 and e["stand"] == {"abgeschlossen": True, "bestehende_nutzung": False,
                                                         "einfuehrung_gesehen": True}
    assert {"Einrichtung", "Hilfe & Support"} <= set(e["menue"])                 # im Einstellungsmenü …
    assert not {"Einrichtung", "Hilfe & Support"} & set(e["seiten"])             # … nicht in der Seitenleiste
    assert e["zweiter_start_fenster"] == 0


@pytest.mark.gui
@pytest.mark.langsam
def test_ohne_video_direkt_zur_bestaetigung(tmp_path):
    e = _lauf(_daten(tmp_path / "Daten"))
    assert e["einfuehrung"] == 0 and e["zustimmungsfenster"] == 1 and e["einrichtungscheck"] == 1
    assert e["farben"] == {"hintergrund": "#568bc1", "seitenleiste": "#324a62", "akzent": "Blau"}   # F32: neue Nutzer starten blau


@pytest.mark.gui
@pytest.mark.langsam
def test_schon_benutztes_konto_wird_nie_eingerichtet(tmp_path):
    daten = tmp_path / "Daten"
    (daten / "Hobby_Ordner").mkdir(parents=True)
    (daten / "app_einstellungen.json").write_text(json.dumps({"akzentfarbe": "Blau"}), encoding="utf-8")
    (daten / "Hobby_Ordner" / "Gitarre.json").write_text(json.dumps({"typ": "hobby", "id": "x", "hobbyname": "Gitarre"}),
                                                           encoding="utf-8")
    video = tmp_path / "Einfuehrung"
    video.mkdir()
    (video / "DLife_Einfuehrung.mp4").write_bytes(b"\x00" * 128)
    e = _lauf({**_daten(daten), "ERSTSTART_VIDEO": str(video)})
    assert e["bestehende_nutzung"] and e["einfuehrung"] == 0 and e["video_gestartet"] == 0
    assert e["zustimmungsfenster"] == 1                                          # neue Rechtstexte: einmal bestätigen
    assert e["einrichtungscheck"] == 0                                           # aber nie eine Einrichtung
    assert e["stand"]["bestehende_nutzung"] and e["stand"]["abgeschlossen"]
    assert e["zweiter_start_fenster"] == 0


@pytest.mark.gui
@pytest.mark.langsam
def test_demo_modus_gekennzeichnet_ohne_erststart(tmp_path):
    from src.application.services import demo
    ordner = demo.vorbereiten(tmp_path / "Demo")
    e = _lauf({**_daten(ordner), "DLIVE_DEMO": "1"})
    assert "DEMO" in e["titel"] and e["demo_banner"]
    assert e["begruessung"] == f"Willkommen bei DLife, {demo.PROFILNAME}"
    assert e["zustimmungsfenster"] == 0 and e["einrichtungscheck"] == 0 and e["protokoll_zeilen"] == 0
    assert e["farben"] == {"hintergrund": "#568bc1", "seitenleiste": "#324a62", "akzent": "Blau"}   # wie auf den README-Bildern


@pytest.mark.gui
@pytest.mark.langsam
def test_bestehendes_konto_ohne_einstellungsdatei_behaelt_sein_aussehen(tmp_path):
    """F32: Blau gilt nur für neue Profile. Ein schon benutztes Konto ohne gespeicherte Farben bleibt grau."""
    daten = tmp_path / "Daten"
    (daten / "Hobby_Ordner").mkdir(parents=True)
    (daten / "Hobby_Ordner" / "Gitarre.json").write_text(json.dumps({"typ": "hobby", "id": "x", "hobbyname": "Gitarre"}),
                                                           encoding="utf-8")
    e = _lauf(_daten(daten))
    assert e["bestehende_nutzung"]
    assert e["farben"]["hintergrund"] == "#E0E0E0" and e["farben"]["seitenleiste"] == "#BDBDBD"


@pytest.mark.gui
@pytest.mark.langsam
def test_abgebrochener_erststart_verliert_die_einfuehrung_nicht(tmp_path):
    """Abnahmetest B1: Rechtstexte beim allerersten Start abgelehnt (DLife hat da schon Ordner und Datenbank angelegt)
    → beim nächsten Start ist das Profil trotzdem neu: Bestätigung und kurze Einrichtungsprüfung erscheinen."""
    daten = tmp_path / "Daten"
    erst = _lauf({**_daten(daten), "ERSTSTART_ABLEHNEN": "1"})
    assert erst["abgelehnt"] and "dlive_main.db" in erst["eintraege"]
    assert not (daten / "Einstellungen" / "zustimmungen.jsonl").exists()
    zweit = _lauf(_daten(daten))
    assert not zweit["bestehende_nutzung"]
    assert zweit["zustimmungsfenster"] == 1 and zweit["einrichtungscheck"] == 1
    assert zweit["stand"]["abgeschlossen"] and not zweit["stand"]["bestehende_nutzung"]
